import csv
import json
from datetime import datetime, timezone
from pathlib import Path

# Eingebauter Notfall-Fallback, falls weder rules.json noch ein "default"-Eintrag existiert
HARDCODED_FALLBACK_RULES = {
    "min_temp_c": 2.0,
    "max_temp_c": 8.0,
    "critical_min_temp_c": 1.0,
    "critical_max_temp_c": 10.0,
    "max_transport_minutes": 120,
}


def load_rules(rules_path: str = "rules.json") -> dict:
    """Lädt die Regelkonfiguration aus einer JSON-Datei und normalisiert die Schlüssel."""
    path = Path(rules_path)
    if not path.exists():
        print(f"[HINWEIS] Regeldatei '{rules_path}' nicht gefunden. Nutze Standardwerte.")
        return {"default": HARDCODED_FALLBACK_RULES.copy()}

    with open(path, mode="r", encoding="utf-8") as file:
        raw_rules = json.load(file)

    normalized_rules = {
        sample_type.strip().lower(): config
        for sample_type, config in raw_rules.items()
    }

    if "default" not in normalized_rules:
        normalized_rules["default"] = HARDCODED_FALLBACK_RULES.copy()

    return normalized_rules


def get_rules_for_sample(sample_type: str, rules: dict) -> tuple[dict, bool]:
    """
    Ermittelt die passenden Grenzwerte für einen Probentyp.
    Gibt ein Tupel (Regelwerk, is_fallback) zurück.
    """
    key = (sample_type or "").strip().lower()
    default_rule = rules.get("default", HARDCODED_FALLBACK_RULES)

    if key in rules and key != "default":
        merged_rule = {**default_rule, **rules[key]}
        return merged_rule, False

    return default_rule, True


def check_sample(sample: dict, rules: dict) -> list[dict]:
    """Prüft eine Probe anhand ihrer typabhängigen Grenzwerte und gibt Alarme zurück."""
    alerts = []
    temp = float(sample["temperature_c"])
    minutes = int(sample["transport_minutes"])
    sample_type = sample.get("sample_type", "Unbekannt")

    thresholds, used_fallback = get_rules_for_sample(sample_type, rules)
    rule_source = "Standard-Fallback" if used_fallback else sample_type

    min_temp = thresholds["min_temp_c"]
    max_temp = thresholds["max_temp_c"]
    crit_min_temp = thresholds["critical_min_temp_c"]
    crit_max_temp = thresholds["critical_max_temp_c"]
    max_minutes = thresholds["max_transport_minutes"]

    if temp < min_temp:
        severity = "CRITICAL" if temp < crit_min_temp else "WARNING"
        alerts.append({
            "severity": severity,
            "type": "TEMPERATURE_LOW",
            "applied_rule": rule_source,
            "message": f"Unterkühlung ({temp} °C - Minimum: {min_temp} °C)"
        })
    elif temp > max_temp:
        severity = "CRITICAL" if temp > crit_max_temp else "WARNING"
        alerts.append({
            "severity": severity,
            "type": "TEMPERATURE_HIGH",
            "applied_rule": rule_source,
            "message": f"Überhitzung ({temp} °C - Maximum: {max_temp} °C)"
        })

    if minutes > max_minutes:
        alerts.append({
            "severity": "CRITICAL",
            "type": "TRANSPORT_TIMEOUT",
            "applied_rule": rule_source,
            "message": f"Transportzeit überschritten ({minutes} Min. - Maximum: {max_minutes} Min.)"
        })

    return alerts


def load_samples_from_csv(csv_path: str) -> list[dict]:
    """Lädt Probendaten aus einer klassischen CSV-Datei."""
    with open(csv_path, mode="r", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def _parse_iso_timestamp(timestamp_str: str) -> datetime:
    """Parst einen ISO-8601-Zeitstempel (inkl. 'Z'-Suffix) in ein datetime-Objekt."""
    normalized = timestamp_str.strip().replace("Z", "+00:00")
    return datetime.fromisoformat(normalized)


def _calculate_transport_minutes(collected_str: str | None, effective_str: str | None, spec_id: str) -> int:
    """Berechnet die Transportdauer in Minuten aus Abnahme- und Messzeitpunkt."""
    if not collected_str or not effective_str:
        return 0

    collected_dt = _parse_iso_timestamp(collected_str)
    effective_dt = _parse_iso_timestamp(effective_str)

    # Falls nur einer der beiden Zeitstempel eine Zeitzone trägt, beide auf UTC angleichen
    if (collected_dt.tzinfo is None) != (effective_dt.tzinfo is None):
        collected_dt = collected_dt.replace(tzinfo=timezone.utc)
        effective_dt = effective_dt.replace(tzinfo=timezone.utc)

    delta_minutes = round((effective_dt - collected_dt).total_seconds() / 60)

    if delta_minutes < 0:
        raise ValueError(
            f"Ungültige Zeitstempel für Probe '{spec_id}': "
            f"effectiveDateTime ({effective_str}) liegt vor collectedDateTime ({collected_str})."
        )

    return delta_minutes


def load_samples_from_fhir(fhir_path: str) -> list[dict]:
    """Parst ein HL7-FHIR-Bundle (Specimen + Observation) und berechnet die Transportdauer."""
    with open(fhir_path, mode="r", encoding="utf-8") as file:
        bundle = json.load(file)

    if bundle.get("resourceType") != "Bundle":
        raise ValueError("Ungültiges FHIR-Format: 'resourceType' muss 'Bundle' sein.")

    specimens = {}
    observations = []

    for entry in bundle.get("entry", []):
        resource = entry.get("resource", {})
        res_type = resource.get("resourceType")

        if res_type == "Specimen":
            spec_id = resource.get("id")
            collection = resource.get("collection", {})
            specimens[spec_id] = {
                "sample_type": resource.get("type", {}).get("text", "Unbekannt"),
                "origin": collection.get("collector", {}).get("display", "Unbekannt"),
                "collected_at": collection.get("collectedDateTime"),
            }
        elif res_type == "Observation":
            observations.append(resource)

    normalized_samples = []
    for obs in observations:
        ref = obs.get("subject", {}).get("reference", "")
        spec_id = ref.split("/")[-1] if "/" in ref else ref
        spec_info = specimens.get(
            spec_id,
            {"sample_type": "Unbekannt", "origin": "Unbekannt", "collected_at": None},
        )

        temp_value = obs.get("valueQuantity", {}).get("value")
        effective_at = obs.get("effectiveDateTime")

        duration = _calculate_transport_minutes(
            spec_info["collected_at"],
            effective_at,
            spec_id,
        )

        normalized_samples.append({
            "sample_id": spec_id,
            "sample_type": spec_info["sample_type"],
            "origin": spec_info["origin"],
            "temperature_c": temp_value,
            "transport_minutes": duration,
        })

    return normalized_samples


def export_alerts_to_json(alert_records: list[dict], output_path: str, source_format: str) -> None:
    """Speichert alle erkannten Alarme als nachvollziehbares JSON-Protokoll."""
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source_format": source_format,
        "total_alerts": len(alert_records),
        "alerts": alert_records
    }

    with open(output_path, mode="w", encoding="utf-8") as json_file:
        json.dump(report, json_file, indent=4, ensure_ascii=False)


def analyze_shipments(
    input_path: str,
    json_output_path: str,
    rules_path: str = "rules.json"
) -> None:
    """Erkennt das Eingabeformat (CSV oder HL7 FHIR), prüft Grenzwerte und exportiert Alarme."""
    rules = load_rules(rules_path)

    if input_path.lower().endswith(".json"):
        samples = load_samples_from_fhir(input_path)
        source_format = "HL7 FHIR R4 Bundle"
    else:
        samples = load_samples_from_csv(input_path)
        source_format = "CSV"

    total_samples = len(samples)
    critical_samples = 0
    all_alert_records = []

    print("=" * 70)
    print(f"MED-SAMPLE-TRACKER ({source_format}) | {datetime.now().strftime('%d.%m.%Y %H:%M')}")
    print("=" * 70)

    for row in samples:
        alerts = check_sample(row, rules)
        _, used_fallback = get_rules_for_sample(row.get("sample_type", ""), rules)
        fallback_hint = " [Regel: Standard-Fallback]" if used_fallback else ""

        if alerts:
            critical_samples += 1
            print(f"[ALARM] Probe {row['sample_id']} ({row['sample_type']} aus {row['origin']}){fallback_hint}:")
            for alert in alerts:
                print(f"        -> [{alert['severity']}] {alert['message']}")
                all_alert_records.append({
                    "sample_id": row["sample_id"],
                    "sample_type": row["sample_type"],
                    "origin": row["origin"],
                    "severity": alert["severity"],
                    "type": alert["type"],
                    "applied_rule": alert["applied_rule"],
                    "message": alert["message"]
                })
        else:
            print(f"[OK]    Probe {row['sample_id']} ({row['sample_type']}){fallback_hint} - Werte im Normbereich.")

    export_alerts_to_json(all_alert_records, json_output_path, source_format)

    print("-" * 70)
    print(f"Zusammenfassung: {total_samples} Proben geprüft | {critical_samples} auffällige Proben")
    print(f"Protokoll gespeichert unter: {json_output_path}")
    print("=" * 70)


if __name__ == "__main__":
    analyze_shipments("fhir_bundle.json", "alerts.json", "rules.json")
    