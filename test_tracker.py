import json
import pytest
from tracker import (
    HARDCODED_FALLBACK_RULES,
    check_sample,
    get_rules_for_sample,
    load_rules,
    load_samples_from_fhir,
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


def make_sample(temp=5.0, minutes=60, sample_type="Vollblut"):
    """Hilfsfunktion zur Erzeugung eines gültigen Proben-Dictionaries."""
    return {
        "sample_id": "SMP-TEST-001",
        "sample_type": sample_type,
        "origin": "Testlabor",
        "temperature_c": temp,
        "transport_minutes": minutes,
    }


# ==============================================================================
# 1. TESTS FÜR check_sample() - NORMBEREICH & EXAKTE GRENZWERTE
# ==============================================================================


@pytest.mark.parametrize(
    "temp, minutes",
    [
        (5.0, 60),    # Mitte im Normbereich
        (2.0, 60),    # Exakter unterer Temperatur-Grenzwert (inklusive)
        (8.0, 60),    # Exakter oberer Temperatur-Grenzwert (inklusive)
        (5.0, 120),   # Exakter maximaler Transportzeit-Grenzwert (inklusive)
        (2.0, 120),   # Beide Grenzwerte exakt am Rand
        (8.0, 120),   # Beide Grenzwerte exakt am oberen Rand
    ],
)
def test_check_sample_normal_and_exact_boundaries(sample_rules, temp, minutes):
    """Werte im Normbereich sowie exakt auf den Grenzwerten dürfen keinen Alarm auslösen."""
    sample = make_sample(temp=temp, minutes=minutes)
    alerts = check_sample(sample, sample_rules)
    assert alerts == []


# ==============================================================================
# 2. TESTS FÜR check_sample() - TEMPERATUR (WARNING VS. CRITICAL)
# ==============================================================================


@pytest.mark.parametrize(
    "temp, expected_severity",
    [
        (1.9, "WARNING"),   # Knapp unter min_temp_c (2.0), aber >= critical_min_temp_c (1.0)
        (1.0, "WARNING"),   # Exakt auf critical_min_temp_c (1.0 -> noch WARNING, da < 1.0 für CRITICAL nötig)
        (0.9, "CRITICAL"),  # Knapp unter critical_min_temp_c (1.0)
        (-5.0, "CRITICAL"), # Stark unterkühlt
    ],
)
def test_check_sample_low_temperature_thresholds(sample_rules, temp, expected_severity):
    """Prüft Unterkühlung inklusive exaktem Übergang von WARNING zu CRITICAL."""
    sample = make_sample(temp=temp, minutes=60)
    alerts = check_sample(sample, sample_rules)

    assert len(alerts) == 1
    assert alerts[0]["type"] == "TEMPERATURE_LOW"
    assert alerts[0]["severity"] == expected_severity
    assert f"{temp} °C" in alerts[0]["message"]


@pytest.mark.parametrize(
    "temp, expected_severity",
    [
        (8.1, "WARNING"),   # Knapp über max_temp_c (8.0), aber <= critical_max_temp_c (10.0)
        (10.0, "WARNING"),  # Exakt auf critical_max_temp_c (10.0 -> noch WARNING, da > 10.0 für CRITICAL nötig)
        (10.1, "CRITICAL"), # Knapp über critical_max_temp_c (10.0)
        (25.0, "CRITICAL"), # Stark überhitzt
    ],
)
def test_check_sample_high_temperature_thresholds(sample_rules, temp, expected_severity):
    """Prüft Überhitzung inklusive exaktem Übergang von WARNING zu CRITICAL."""
    sample = make_sample(temp=temp, minutes=60)
    alerts = check_sample(sample, sample_rules)

    assert len(alerts) == 1
    assert alerts[0]["type"] == "TEMPERATURE_HIGH"
    assert alerts[0]["severity"] == expected_severity
    assert f"{temp} °C" in alerts[0]["message"]


# ==============================================================================
# 3. TESTS FÜR check_sample() - TRANSPORTZEIT & KOMBINIERTE ALARME
# ==============================================================================


def test_check_sample_transport_timeout(sample_rules):
    """Eine Überschreitung um 1 Minute löst einen CRITICAL TRANSPORT_TIMEOUT aus."""
    sample = make_sample(temp=5.0, minutes=121)
    alerts = check_sample(sample, sample_rules)

    assert len(alerts) == 1
    assert alerts[0]["type"] == "TRANSPORT_TIMEOUT"
    assert alerts[0]["severity"] == "CRITICAL"
    assert "121 Min." in alerts[0]["message"]


def test_check_sample_multiple_alerts_combined(sample_rules):
    """Gleichzeitige Temperatur- und Zeitüberschreitung erzeugt zwei separate Alarme."""
    sample = make_sample(temp=11.4, minutes=140)
    alerts = check_sample(sample, sample_rules)

    assert len(alerts) == 2
    alert_types = {a["type"] for a in alerts}
    assert alert_types == {"TEMPERATURE_HIGH", "TRANSPORT_TIMEOUT"}


# ==============================================================================
# 4. TESTS FÜR PROBENSPEZIFISCHE REGELN & FALLBACKS
# ==============================================================================


def test_check_sample_specific_rule_plasma(sample_rules):
    """Prüft, ob für 'Plasma' die spezifischen Tiefkühl-Regeln angewendet werden."""
    # -22.0 °C und 200 Min. wären für Standardproben fatal, für Plasma aber völlig im Normbereich
    valid_plasma = make_sample(temp=-22.0, minutes=200, sample_type="Plasma")
    assert check_sample(valid_plasma, sample_rules) == []

    # -15.0 °C ist für Plasma bereits eine Überhitzung (WARNING)
    warm_plasma = make_sample(temp=-15.0, minutes=100, sample_type="Plasma")
    alerts = check_sample(warm_plasma, sample_rules)
    assert len(alerts) == 1
    assert alerts[0]["type"] == "TEMPERATURE_HIGH"
    assert alerts[0]["severity"] == "WARNING"
    assert alerts[0]["applied_rule"] == "Plasma"


def test_unknown_sample_type_uses_fallback(sample_rules):
    """Unbekannte Probentypen müssen auf 'default' zurückfallen und dies kennzeichnen."""
    sample = make_sample(temp=9.0, minutes=60, sample_type="Liquor")
    alerts = check_sample(sample, sample_rules)

    assert len(alerts) == 1
    assert alerts[0]["applied_rule"] == "Standard-Fallback"


def test_load_rules_missing_file_uses_hardcoded_fallback(tmp_path):
    """Fehlt die rules.json komplett, greift HARDCODED_FALLBACK_RULES ohne Absturz."""
    non_existent = tmp_path / "does_not_exist.json"
    rules = load_rules(str(non_existent))
    assert rules["default"] == HARDCODED_FALLBACK_RULES


# ==============================================================================
# 5. TESTS FÜR FEHLERHAFTE & UNVOLLSTÄNDIGE HL7-FHIR-BUNDLES
# ==============================================================================


def test_fhir_invalid_json_syntax(tmp_path):
    """Syntaktisch kaputtes JSON wirft einen JSONDecodeError."""
    bad_file = tmp_path / "broken.json"
    bad_file.write_text("{ invalid json !!!", encoding="utf-8")

    with pytest.raises(json.JSONDecodeError):
        load_samples_from_fhir(str(bad_file))


def test_fhir_wrong_resource_type(tmp_path):
    """Ein FHIR-Objekt, das kein 'Bundle' ist (z. B. 'Patient'), wirft ValueError."""
    wrong_type_file = tmp_path / "patient.json"
    wrong_type_file.write_text(
        json.dumps({"resourceType": "Patient", "id": "pat-1"}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Ungültiges FHIR-Format"):
        load_samples_from_fhir(str(wrong_type_file))


def test_fhir_empty_bundle(tmp_path):
    """Ein leeres Bundle ohne 'entry'-Liste gibt eine leere Probenliste zurück."""
    empty_bundle = tmp_path / "empty.json"
    empty_bundle.write_text(
        json.dumps({"resourceType": "Bundle", "type": "collection"}),
        encoding="utf-8",
    )

    assert load_samples_from_fhir(str(empty_bundle)) == []


def test_fhir_orphan_observation_without_specimen(tmp_path):
    """Fehlt die referenzierte Specimen-Ressource, werden saubere 'Unbekannt'-Defaults gesetzt."""
    orphan_bundle = {
        "resourceType": "Bundle",
        "entry": [
            {
                "resource": {
                    "resourceType": "Observation",
                    "subject": {"reference": "Specimen/SMP-MISSING"},
                    "valueQuantity": {"value": 6.5},
                    "effectiveDateTime": [
                        {
                            "url": "https://example.org/fhir/StructureDefinition/transport-duration-minutes",
                            "valueInteger": 50,
                        }
                    ],
                }
            }
        ],
    }
    file_path = tmp_path / "orphan.json"
    file_path.write_text(json.dumps(orphan_bundle), encoding="utf-8")

    samples = load_samples_from_fhir(str(file_path))
    assert len(samples) == 1
    assert samples[0]["sample_id"] == "SMP-MISSING"
    assert samples[0]["sample_type"] == "Unbekannt"
    assert samples[0]["origin"] == "Unbekannt"
    assert samples[0]["temperature_c"] == 6.5
    assert samples[0]["transport_minutes"] == 50


def test_fhir_missing_extension_defaults_duration_to_zero(tmp_path):
    """Fehlt die Transportdauer-Extension in der Observation, wird 0 Minuten angenommen."""
    no_ext_bundle = {
        "resourceType": "Bundle",
        "entry": [
            {
                "resource": {
                    "resourceType": "Specimen",
                    "id": "SMP-2026-999",
                    "type": {"text": "Vollblut"},
                }
            },
            {
                "resource": {
                    "resourceType": "Observation",
                    "subject": {"reference": "Specimen/SMP-2026-999"},
                    "valueQuantity": {"value": 4.0},
                }
            },
        ],
    }
    file_path = tmp_path / "no_ext.json"
    file_path.write_text(json.dumps(no_ext_bundle), encoding="utf-8")

    samples = load_samples_from_fhir(str(file_path))
    assert len(samples) == 1
    assert samples[0]["transport_minutes"] == 0
