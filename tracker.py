import csv
import json
from datetime import datetime

# Medizinische Grenzwerte für den gekühlten Probentransport
MIN_TEMP_C = 2.0
MAX_TEMP_C = 8.0
CRITICAL_MIN_TEMP_C = 1.0
CRITICAL_MAX_TEMP_C = 10.0
MAX_TRANSPORT_MINUTES = 120


def check_sample(sample: dict) -> list[dict]:
    """Prüft eine Probe und gibt strukturierte Alarme mit Schweregrad zurück."""
    alerts = []
    temp = float(sample["temperature_c"])
    minutes = int(sample["transport_minutes"])

    if temp < MIN_TEMP_C:
        severity = "CRITICAL" if temp < CRITICAL_MIN_TEMP_C else "WARNING"
        alerts.append({
            "severity": severity,
            "type": "TEMPERATURE_LOW",
            "message": f"Unterkühlung ({temp} °C - Minimum: {MIN_TEMP_C} °C)"
        })
    elif temp > MAX_TEMP_C:
        severity = "CRITICAL" if temp > CRITICAL_MAX_TEMP_C else "WARNING"
        alerts.append({
            "severity": severity,
            "type": "TEMPERATURE_HIGH",
            "message": f"Überhitzung ({temp} °C - Maximum: {MAX_TEMP_C} °C)"
        })

    if minutes > MAX_TRANSPORT_MINUTES:
        alerts.append({
            "severity": "CRITICAL",
            "type": "TRANSPORT_TIMEOUT",
            "message": f"Transportzeit überschritten ({minutes} Min. - Maximum: {MAX_TRANSPORT_MINUTES} Min.)"
        })

    return alerts


def load_samples_from_csv(csv_path: str) -> list[dict]:
    """Lädt Probendaten aus einer klassischen CSV-Datei."""
    with open(csv_path, mode="r", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def load_samples_from_fhir(fhir_path: str) -> list[dict]:
    """Parst ein HL7-FHIR-Bundle (Specimen + Observation) in ein einheitliches Format."""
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
            specimens[spec_id] = {
                "sample_type": resource.get("type", {}).get("text", "Unbekannt"),
                "origin": resource.get("collection", {}).get("collector", {}).get("display", "Unbekannt")
            }
        elif res_type == "Observation":
            observations.append(resource)

    normalized_samples = []
    for obs in observations:
        # Referenz wie "Specimen/SMP-2026-101" auflösen
        ref = obs.get("subject", {}).get("reference", "")
        spec_id = ref.split("/")[-1] if "/" in ref else ref
        spec_info = specimens.get(spec_id, {"sample_type": "Unbekannt", "origin": "Unbekannt"})

        temp_value = obs.get("valueQuantity", {}).get("value")

        # Transportdauer aus der FHIR-Extension auslesen
        duration = 0
        for ext in obs.get("extension", []):
            if "transport-duration-minutes" in ext.get("url", ""):
                duration = ext.get("valueInteger", 0)

        normalized_samples.append({
            "sample_id": spec_id,
            "sample_type": spec_info["sample_type"],
            "origin": spec_info["origin"],
            "temperature_c": temp_value,
            "transport_minutes": duration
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


def analyze_shipments(input_path: str, json_output_path: str) -> None:
    """Erkennt das Eingabeformat (CSV oder HL7 FHIR), prüft Grenzwerte und exportiert Alarme."""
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
        alerts = check_sample(row)

        if alerts:
            critical_samples += 1
            print(f"[ALARM] Probe {row['sample_id']} ({row['sample_type']} aus {row['origin']}):")
            for alert in alerts:
                print(f"        -> [{alert['severity']}] {alert['message']}")
                all_alert_records.append({
                    "sample_id": row["sample_id"],
                    "sample_type": row["sample_type"],
                    "origin": row["origin"],
                    "severity": alert["severity"],
                    "type": alert["type"],
                    "message": alert["message"]
                })
        else:
            print(f"[OK]    Probe {row['sample_id']} ({row['sample_type']}) - Werte im Normbereich.")

    export_alerts_to_json(all_alert_records, json_output_path, source_format)

    print("-" * 70)
    print(f"Zusammenfassung: {total_samples} Proben geprüft | {critical_samples} auffällige Proben")
    print(f"Protokoll gespeichert unter: {json_output_path}")
    print("=" * 70)


if __name__ == "__main__":
    # Standardmäßig HL7-FHIR-Bundle prüfen (alternativ "samples.csv" übergeben)
    analyze_shipments("fhir_bundle.json", "alerts.json")