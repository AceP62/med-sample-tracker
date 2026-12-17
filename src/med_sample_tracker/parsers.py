"""Parser für medizinische Transportdaten im CSV- und HL7-FHIR-R4-Format."""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from med_sample_tracker.models import SampleRecord, TemperatureReading


def parse_iso_timestamp(timestamp_str: str) -> datetime:
    """Parst einen ISO-8601-Zeitstempel (inkl. 'Z'-Suffix) in ein datetime-Objekt."""
    normalized = timestamp_str.strip().replace("Z", "+00:00")
    return datetime.fromisoformat(normalized)


def _align_timezones(dt_a: datetime, dt_b: datetime) -> tuple[datetime, datetime]:
    """Gleicht zwei Zeitstempel auf UTC an, falls nur einer eine Zeitzone trägt."""
    if (dt_a.tzinfo is None) != (dt_b.tzinfo is None):
        return dt_a.replace(tzinfo=timezone.utc), dt_b.replace(tzinfo=timezone.utc)
    return dt_a, dt_b


def calculate_transport_minutes(
    collected_str: str | None,
    effective_str: str | None,
    spec_id: str,
) -> int:
    """Berechnet die Transportdauer in Minuten aus Abnahme- und Messzeitpunkt."""
    if not collected_str or not effective_str:
        return 0

    collected_dt, effective_dt = _align_timezones(
        parse_iso_timestamp(collected_str),
        parse_iso_timestamp(effective_str),
    )
    delta_minutes = round((effective_dt - collected_dt).total_seconds() / 60)

    if delta_minutes < 0:
        raise ValueError(
            f"Ungültige Zeitstempel für Probe '{spec_id}': "
            f"effectiveDateTime ({effective_str}) liegt vor collectedDateTime ({collected_str})."
        )

    return delta_minutes


def _sort_readings(readings: list[TemperatureReading]) -> list[TemperatureReading]:
    """Sortiert Messpunkte chronologisch, sofern Zeitstempel vorhanden sind."""

    def sort_key(item: TemperatureReading) -> tuple[int, float]:
        ts = item.get("timestamp")
        if not ts:
            return (1, 0.0)
        dt = parse_iso_timestamp(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (0, dt.timestamp())

    return sorted(readings, key=sort_key)


def load_samples_from_csv(csv_path: str | Path) -> list[SampleRecord]:
    """Lädt Einzel- und Zeitreihen-Probendaten aus einer CSV-Datei.

    Unterstützt sowohl das klassische Format (eine Zeile pro Probe mit
    ``transport_minutes``) als auch Zeitreihen (mehrere Zeilen mit derselben
    ``sample_id`` und optionaler Spalte ``timestamp``).
    """
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"Eingabedatei nicht gefunden: '{csv_path}'")

    grouped_rows: dict[str, list[dict[str, str]]] = defaultdict(list)
    with path.open(mode="r", encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            sample_id = row["sample_id"].strip()
            grouped_rows[sample_id].append(row)

    samples: list[SampleRecord] = []
    for sample_id, rows in grouped_rows.items():
        first = rows[0]
        sample_type = first.get("sample_type", "Unbekannt").strip() or "Unbekannt"
        origin = first.get("origin", "Unbekannt").strip() or "Unbekannt"

        readings: list[TemperatureReading] = [
            {
                "timestamp": (r.get("timestamp") or "").strip() or None,
                "temperature_c": float(r["temperature_c"]),
            }
            for r in rows
        ]
        sorted_readings = _sort_readings(readings)

        raw_minutes = [int(r["transport_minutes"]) for r in rows if r.get("transport_minutes")]
        if raw_minutes:
            duration = max(raw_minutes)
        else:
            timestamps = [r["timestamp"] for r in sorted_readings if r["timestamp"]]
            if len(timestamps) >= 2:
                duration = calculate_transport_minutes(timestamps[0], timestamps[-1], sample_id)
            else:
                duration = 0

        samples.append(
            {
                "sample_id": sample_id,
                "sample_type": sample_type,
                "origin": origin,
                "temperature_c": sorted_readings[-1]["temperature_c"],
                "transport_minutes": duration,
                "readings": sorted_readings,
            }
        )
    return samples


def load_samples_from_fhir(fhir_path: str | Path) -> list[SampleRecord]:
    """Parst ein HL7-FHIR-R4-Bundle (inkl. mehrerer Observations pro Specimen)."""
    path = Path(fhir_path)
    if not path.exists():
        raise FileNotFoundError(f"Eingabedatei nicht gefunden: '{fhir_path}'")

    with path.open(mode="r", encoding="utf-8") as file:
        bundle = json.load(file)

    if not isinstance(bundle, dict) or bundle.get("resourceType") != "Bundle":
        raise ValueError("Ungültiges FHIR-Format: 'resourceType' muss 'Bundle' sein.")

    specimens: dict[str, dict[str, str | None]] = {}
    observations_by_spec: dict[str, list[dict]] = defaultdict(list)

    for entry in bundle.get("entry", []):
        resource = entry.get("resource", {})
        res_type = resource.get("resourceType")

        if res_type == "Specimen":
            spec_id = resource.get("id")
            if not spec_id:
                continue
            collection = resource.get("collection", {})
            specimens[spec_id] = {
                "sample_type": resource.get("type", {}).get("text", "Unbekannt"),
                "origin": collection.get("collector", {}).get("display", "Unbekannt"),
                "collected_at": collection.get("collectedDateTime"),
            }
        elif res_type == "Observation":
            ref = resource.get("subject", {}).get("reference", "")
            spec_id = ref.split("/")[-1] if "/" in ref else ref
            observations_by_spec[spec_id].append(resource)

    normalized_samples: list[SampleRecord] = []
    for spec_id, obs_list in observations_by_spec.items():
        spec_info = specimens.get(
            spec_id,
            {"sample_type": "Unbekannt", "origin": "Unbekannt", "collected_at": None},
        )

        readings: list[TemperatureReading] = []
        for obs in obs_list:
            temp_value = obs.get("valueQuantity", {}).get("value")
            if temp_value is None:
                raise ValueError(
                    f"Observation für Probe '{spec_id}' enthält keinen gültigen Temperaturwert."
                )
            readings.append(
                {
                    "timestamp": obs.get("effectiveDateTime"),
                    "temperature_c": float(temp_value),
                }
            )

        sorted_readings = _sort_readings(readings)
        latest_ts = next(
            (r["timestamp"] for r in reversed(sorted_readings) if r["timestamp"]),
            None,
        )
        duration = calculate_transport_minutes(
            spec_info["collected_at"],
            latest_ts,
            spec_id,
        )

        normalized_samples.append(
            {
                "sample_id": spec_id,
                "sample_type": spec_info["sample_type"] or "Unbekannt",
                "origin": spec_info["origin"] or "Unbekannt",
                "temperature_c": sorted_readings[-1]["temperature_c"],
                "transport_minutes": duration,
                "readings": sorted_readings,
            }
        )

    return normalized_samples


def load_samples(input_path: str | Path) -> tuple[list[SampleRecord], str]:
    """Erkennt das Eingabeformat anhand der Dateiendung und lädt die Proben."""
    path = Path(input_path)
    if path.suffix.lower() == ".json":
        return load_samples_from_fhir(path), "HL7 FHIR R4 Bundle"
    if path.suffix.lower() == ".csv":
        return load_samples_from_csv(path), "CSV"
    raise ValueError(
        f"Nicht unterstütztes Dateiformat '{path.suffix}'. Erwartet wird '.json' oder '.csv'."
    )
