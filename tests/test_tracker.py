"""Unit- und Integrationstests für den Med-Sample-Tracker."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from med_sample_tracker.analyzer import (
    analyze_sample,
    analyze_samples,
    calculate_mkt,
    calculate_series_stats,
    calculate_temperature_trend,
)
from med_sample_tracker.cli import main as cli_main
from med_sample_tracker.parsers import (
    calculate_transport_minutes,
    load_samples,
    load_samples_from_csv,
    load_samples_from_fhir,
)
from med_sample_tracker.reporter import (
    export_alerts_to_csv,
    export_alerts_to_json,
    export_alerts_to_markdown,
    export_report,
)
from med_sample_tracker.rules import (
    HARDCODED_FALLBACK_RULES,
    load_rules,
)


@pytest.fixture
def sample_rules():
    """Stellt ein konsistentes Regelwerk für alle Tests bereit."""
    return {
        "default": {
            "min_temp_c": 2.0,
            "max_temp_c": 8.0,
            "critical_min_temp_c": 1.0,
            "critical_max_temp_c": 10.0,
            "max_transport_minutes": 120,
        },
        "plasma": {
            "min_temp_c": -30.0,
            "max_temp_c": -18.0,
            "critical_min_temp_c": -40.0,
            "critical_max_temp_c": -10.0,
            "max_transport_minutes": 240,
        },
    }


def make_sample(temp: float = 5.0, minutes: int = 60, sample_type: str = "Vollblut") -> dict:
    """Hilfsfunktion zur Erzeugung eines gültigen Proben-Datensatzes."""
    return {
        "sample_id": "SMP-TEST-001",
        "sample_type": sample_type,
        "origin": "Testlabor Graz",
        "temperature_c": temp,
        "transport_minutes": minutes,
    }


# ==============================================================================
# 1. TESTS FÜR analyze_sample() – NORMBEREICH & EXAKTE GRENZWERTE
# ==============================================================================


@pytest.mark.parametrize(
    "temp, minutes",
    [
        (5.0, 60),
        (2.0, 60),
        (8.0, 60),
        (5.0, 120),
        (2.0, 120),
        (8.0, 120),
    ],
)
def test_normal_and_exact_boundaries(sample_rules, temp, minutes):
    sample = make_sample(temp=temp, minutes=minutes)
    assert analyze_sample(sample, sample_rules) == []


@pytest.mark.parametrize(
    "temp, expected_severity",
    [
        (1.9, "WARNING"),
        (1.0, "WARNING"),
        (0.9, "CRITICAL"),
        (-5.0, "CRITICAL"),
    ],
)
def test_low_temperature_thresholds(sample_rules, temp, expected_severity):
    alerts = analyze_sample(make_sample(temp=temp), sample_rules)
    assert len(alerts) == 1
    assert alerts[0]["type"] == "TEMPERATURE_LOW"
    assert alerts[0]["severity"] == expected_severity


@pytest.mark.parametrize(
    "temp, expected_severity",
    [
        (8.1, "WARNING"),
        (10.0, "WARNING"),
        (10.1, "CRITICAL"),
        (25.0, "CRITICAL"),
    ],
)
def test_high_temperature_thresholds(sample_rules, temp, expected_severity):
    alerts = analyze_sample(make_sample(temp=temp), sample_rules)
    assert len(alerts) == 1
    assert alerts[0]["type"] == "TEMPERATURE_HIGH"
    assert alerts[0]["severity"] == expected_severity


def test_transport_timeout_and_combined_alerts(sample_rules):
    sample = make_sample(temp=11.4, minutes=140)
    alerts, affected = analyze_samples([sample], sample_rules)
    assert affected == 1
    assert len(alerts) == 2
    assert {a["type"] for a in alerts} == {"TEMPERATURE_HIGH", "TRANSPORT_TIMEOUT"}


def test_specific_rule_plasma_and_unknown_fallback(sample_rules):
    assert (
        analyze_sample(make_sample(temp=-22.0, minutes=200, sample_type="Plasma"), sample_rules)
        == []
    )

    warm_plasma = analyze_sample(
        make_sample(temp=-15.0, minutes=100, sample_type="Plasma"), sample_rules
    )
    assert warm_plasma[0]["applied_rule"] == "Plasma"
    assert warm_plasma[0]["severity"] == "WARNING"

    unknown_sample = analyze_sample(
        make_sample(temp=9.0, minutes=60, sample_type="Liquor"), sample_rules
    )
    assert unknown_sample[0]["applied_rule"] == "Standard-Fallback"


# ==============================================================================
# 2. TESTS FÜR rules.py
# ==============================================================================


def test_load_rules_missing_file_uses_hardcoded_fallback(tmp_path: Path):
    rules = load_rules(tmp_path / "does_not_exist.json")
    assert rules["default"] == HARDCODED_FALLBACK_RULES


def test_load_rules_without_default_adds_fallback(tmp_path: Path):
    rules_file = tmp_path / "custom_rules.json"
    rules_file.write_text(json.dumps({"Plasma": {"min_temp_c": -30.0}}), encoding="utf-8")
    rules = load_rules(rules_file)
    assert "plasma" in rules
    assert rules["default"] == HARDCODED_FALLBACK_RULES


# ==============================================================================
# 3. TESTS FÜR parsers.py (ISO-8601, FHIR R4 & CSV)
# ==============================================================================


def test_calculate_transport_minutes_valid_and_utc_z():
    minutes = calculate_transport_minutes(
        "2026-11-24T08:00:00Z",
        "2026-11-24T09:30:00Z",
        "SMP-1",
    )
    assert minutes == 90


def test_calculate_transport_minutes_mixed_timezones():
    minutes = calculate_transport_minutes(
        "2026-11-24T08:00:00",
        "2026-11-24T08:45:00+00:00",
        "SMP-MIX",
    )
    assert minutes == 45


def test_calculate_transport_minutes_negative_raises():
    with pytest.raises(ValueError, match="Ungültige Zeitstempel"):
        calculate_transport_minutes(
            "2026-11-24T10:00:00+01:00",
            "2026-11-24T09:00:00+01:00",
            "SMP-NEG",
        )


def test_fhir_invalid_json_and_wrong_resource_type(tmp_path: Path):
    broken = tmp_path / "broken.json"
    broken.write_text("{ invalid json !!!", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        load_samples_from_fhir(broken)

    patient = tmp_path / "patient.json"
    patient.write_text(json.dumps({"resourceType": "Patient"}), encoding="utf-8")
    with pytest.raises(ValueError, match="Ungültiges FHIR-Format"):
        load_samples_from_fhir(patient)


def test_fhir_empty_bundle(tmp_path: Path):
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"resourceType": "Bundle"}), encoding="utf-8")
    assert load_samples_from_fhir(empty) == []


def test_fhir_orphan_observation_uses_defaults(tmp_path: Path):
    """Observation ohne passende Specimen-Ressource liefert saubere Defaults und 0 Min. Dauer."""
    orphan_bundle = {
        "resourceType": "Bundle",
        "entry": [
            {
                "resource": {
                    "resourceType": "Observation",
                    "subject": {"reference": "Specimen/SMP-MISSING"},
                    "effectiveDateTime": "2026-11-24T10:30:00+01:00",
                    "valueQuantity": {"value": 6.5},
                }
            }
        ],
    }
    file_path = tmp_path / "orphan.json"
    file_path.write_text(json.dumps(orphan_bundle), encoding="utf-8")

    samples = load_samples_from_fhir(file_path)
    assert len(samples) == 1
    assert samples[0]["sample_id"] == "SMP-MISSING"
    assert samples[0]["sample_type"] == "Unbekannt"
    assert samples[0]["origin"] == "Unbekannt"
    assert samples[0]["temperature_c"] == 6.5
    assert samples[0]["transport_minutes"] == 0


def test_fhir_calculates_duration_from_iso_timestamps(tmp_path: Path):
    bundle = {
        "resourceType": "Bundle",
        "entry": [
            {
                "resource": {
                    "resourceType": "Specimen",
                    "id": "SMP-2026-999",
                    "type": {"text": "Vollblut"},
                    "collection": {
                        "collectedDateTime": "2026-11-24T08:00:00+01:00",
                        "collector": {"display": "Klinikum Graz"},
                    },
                }
            },
            {
                "resource": {
                    "resourceType": "Observation",
                    "subject": {"reference": "Specimen/SMP-2026-999"},
                    "effectiveDateTime": "2026-11-24T09:15:00+01:00",
                    "valueQuantity": {"value": 4.0},
                }
            },
        ],
    }
    file_path = tmp_path / "valid.json"
    file_path.write_text(json.dumps(bundle), encoding="utf-8")

    samples = load_samples_from_fhir(file_path)
    assert len(samples) == 1
    assert samples[0]["transport_minutes"] == 75
    assert samples[0]["origin"] == "Klinikum Graz"


def test_load_samples_csv_and_unsupported_extension(tmp_path: Path):
    csv_file = tmp_path / "samples.csv"
    csv_file.write_text(
        "sample_id,sample_type,origin,temperature_c,transport_minutes\n"
        "SMP-1,Vollblut,Graz,4.5,30\n",
        encoding="utf-8",
    )
    samples = load_samples_from_csv(csv_file)
    assert samples[0]["temperature_c"] == 4.5
    assert samples[0]["transport_minutes"] == 30

    _, fmt = load_samples(csv_file)
    assert fmt == "CSV"

    xml_file = tmp_path / "bad.xml"
    xml_file.write_text("<root/>", encoding="utf-8")
    with pytest.raises(ValueError, match="Nicht unterstütztes Dateiformat"):
        load_samples(xml_file)


# ==============================================================================
# 4. TESTS FÜR reporter.py & cli.py
# ==============================================================================


def test_exporters_json_csv_markdown(tmp_path: Path, sample_rules):
    records, affected = analyze_samples([make_sample(temp=11.4, minutes=140)], sample_rules)

    json_out = tmp_path / "out.json"
    export_alerts_to_json(records, json_out, "CSV")
    loaded = json.loads(json_out.read_text(encoding="utf-8"))
    assert loaded["total_alerts"] == 2

    csv_out = tmp_path / "out.csv"
    export_alerts_to_csv(records, csv_out)
    assert "TEMPERATURE_HIGH" in csv_out.read_text(encoding="utf-8")

    md_out = tmp_path / "out.md"
    export_alerts_to_markdown(records, md_out, "CSV", 1, affected)
    assert "| `SMP-TEST-001` |" in md_out.read_text(encoding="utf-8")

    with pytest.raises(ValueError, match="Unbekanntes Exportformat"):
        export_report(records, tmp_path / "out.txt", "txt", "CSV", 1, affected)


def test_cli_end_to_end(tmp_path: Path):
    csv_file = tmp_path / "input.csv"
    csv_file.write_text(
        "sample_id,sample_type,origin,temperature_c,transport_minutes\n"
        "SMP-1,Vollblut,Graz,12.5,50\n",
        encoding="utf-8",
    )
    out_file = tmp_path / "alerts.json"

    exit_code = cli_main(["--input", str(csv_file), "--output", str(out_file), "--format", "json"])
    assert exit_code == 0
    assert out_file.exists()

    report = json.loads(out_file.read_text(encoding="utf-8"))
    assert report["total_alerts"] == 1
    assert report["alerts"][0]["severity"] == "CRITICAL"


def test_cli_missing_input_returns_error_code(tmp_path: Path):
    exit_code = cli_main(["--input", str(tmp_path / "missing.csv")])
    assert exit_code == 1


def test_fhir_timeseries_sorts_and_computes_duration(tmp_path: Path):
    bundle = {
        "resourceType": "Bundle",
        "entry": [
            {
                "resource": {
                    "resourceType": "Specimen",
                    "id": "SMP-TS-TEST",
                    "type": {"text": "Serum"},
                    "collection": {
                        "collectedDateTime": "2026-11-24T08:00:00+01:00",
                        "collector": {"display": "Graz"},
                    },
                }
            },
            {
                "resource": {
                    "resourceType": "Observation",
                    "subject": {"reference": "Specimen/SMP-TS-TEST"},
                    "effectiveDateTime": "2026-11-24T08:30:00+01:00",
                    "valueQuantity": {"value": 9.5},
                }
            },
            {
                "resource": {
                    "resourceType": "Observation",
                    "subject": {"reference": "Specimen/SMP-TS-TEST"},
                    "effectiveDateTime": "2026-11-24T08:10:00+01:00",
                    "valueQuantity": {"value": 9.2},
                }
            },
        ],
    }
    file_path = tmp_path / "ts.json"
    file_path.write_text(json.dumps(bundle), encoding="utf-8")

    samples = load_samples_from_fhir(file_path)
    assert len(samples) == 1
    assert samples[0]["transport_minutes"] == 30
    assert [r["temperature_c"] for r in samples[0]["readings"]] == [9.2, 9.5]


def test_excursion_escalates_to_critical_after_max_minutes(sample_rules):
    sample = {
        "sample_id": "SMP-EXC",
        "sample_type": "Vollblut",
        "origin": "Graz",
        "temperature_c": 9.5,
        "transport_minutes": 40,
        "readings": [
            {"timestamp": "2026-11-24T08:00:00+01:00", "temperature_c": 9.1},
            {"timestamp": "2026-11-24T08:10:00+01:00", "temperature_c": 9.3},
            {"timestamp": "2026-11-24T08:20:00+01:00", "temperature_c": 9.5},
        ],
    }
    alerts = analyze_sample(sample, sample_rules)
    assert len(alerts) == 1
    assert alerts[0]["severity"] == "CRITICAL"
    assert "über 20 Min." in alerts[0]["message"]


def test_calculate_mkt_constant_temperature():
    """Bei konstanter Temperatur muss die MKT exakt dem Ausgangswert entsprechen."""
    assert calculate_mkt([5.0, 5.0, 5.0, 5.0]) == 5.0


def test_calculate_mkt_weights_high_spikes_stronger():
    """Eine hohe Temperaturspitze muss die MKT über den einfachen Durchschnitt heben."""
    temps = [4.0, 4.0, 4.0, 12.0]
    avg = sum(temps) / len(temps)
    mkt = calculate_mkt(temps)
    assert mkt > avg
    assert mkt == 6.82


def test_calculate_mkt_empty_list_raises():
    with pytest.raises(ValueError, match="darf nicht leer sein"):
        calculate_mkt([])


def test_calculate_series_stats():
    sample = {
        "sample_id": "SMP-STAT",
        "sample_type": "Serum",
        "origin": "Graz",
        "temperature_c": 10.5,
        "transport_minutes": 50,
        "readings": [
            {"timestamp": "2026-11-24T08:10:00+01:00", "temperature_c": 6.0},
            {"timestamp": "2026-11-24T08:20:00+01:00", "temperature_c": 9.1},
            {"timestamp": "2026-11-24T08:30:00+01:00", "temperature_c": 9.8},
            {"timestamp": "2026-11-24T08:40:00+01:00", "temperature_c": 10.2},
            {"timestamp": "2026-11-24T08:50:00+01:00", "temperature_c": 10.5},
        ],
    }
    stats = calculate_series_stats(sample)
    assert stats["min_temp_c"] == 6.0
    assert stats["max_temp_c"] == 10.5
    assert stats["avg_temp_c"] == 9.12
    assert stats["mkt_c"] >= stats["avg_temp_c"]


def test_calculate_temperature_trend_warns_before_breach(sample_rules):
    sample = {
        "sample_id": "SMP-TREND",
        "sample_type": "Vollblut",
        "origin": "Graz",
        "temperature_c": 7.4,
        "transport_minutes": 20,
        "readings": [
            {"timestamp": "2026-11-24T08:00:00+01:00", "temperature_c": 6.2},
            {"timestamp": "2026-11-24T08:10:00+01:00", "temperature_c": 6.8},
            {"timestamp": "2026-11-24T08:20:00+01:00", "temperature_c": 7.4},
        ],
    }
    thresholds = sample_rules["default"]
    trend = calculate_temperature_trend(sample, thresholds)
    assert trend["direction"] == "rising"
    assert trend["slope_c_per_min"] == 0.06
    assert trend["warning_message"] is not None
    assert "~10 Min." in trend["warning_message"]


def test_calculate_temperature_trend_single_reading_is_stable(sample_rules):
    sample = {
        "sample_id": "SMP-SINGLE",
        "sample_type": "Vollblut",
        "origin": "Graz",
        "temperature_c": 5.0,
        "transport_minutes": 10,
        "readings": [{"timestamp": None, "temperature_c": 5.0}],
    }
    trend = calculate_temperature_trend(sample, sample_rules["default"])
    assert trend["direction"] == "stable"
    assert trend["slope_c_per_min"] == 0.0
    assert trend["warning_message"] is None
