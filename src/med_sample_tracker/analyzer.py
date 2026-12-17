"""Prüflogik für Einzelmessungen und Temperatur-Zeitreihen."""

from __future__ import annotations

from datetime import timezone

from med_sample_tracker.models import (
    Alert,
    AlertRecord,
    SampleRecord,
    Severity,
    TemperatureReading,
    ThresholdRule,
)
from med_sample_tracker.parsers import parse_iso_timestamp
from med_sample_tracker.rules import get_rules_for_sample


def _longest_excursion_minutes(
    readings: list[TemperatureReading],
    predicate,
) -> int:
    """Berechnet die längste ununterbrochene Dauer (in Min.), in der ``predicate`` zutrifft."""
    max_duration = 0
    start_dt = None

    for reading in readings:
        ts = reading.get("timestamp")
        if not ts:
            continue

        current_dt = parse_iso_timestamp(ts)
        if current_dt.tzinfo is None:
            current_dt = current_dt.replace(tzinfo=timezone.utc)

        if predicate(float(reading["temperature_c"])):
            if start_dt is None:
                start_dt = current_dt
            else:
                duration = round((current_dt - start_dt).total_seconds() / 60)
                max_duration = max(max_duration, duration)
        else:
            start_dt = None

    return max_duration


def _classify_severity(
    extreme_temp: float,
    crit_limit: float,
    excursion_minutes: int,
    max_excursion_minutes: int,
    is_low: bool,
) -> Severity:
    """Bestimmt WARNING vs. CRITICAL anhand von Grenzwert und Excursion-Dauer."""
    beyond_critical = extreme_temp < crit_limit if is_low else extreme_temp > crit_limit
    if beyond_critical or excursion_minutes > max_excursion_minutes:
        return "CRITICAL"
    return "WARNING"


def analyze_sample(
    sample: SampleRecord,
    rules: dict[str, ThresholdRule],
) -> list[Alert]:
    """Prüft eine Probe (Einzelwert oder Zeitreihe) gegen ihre Grenzwerte."""
    alerts: list[Alert] = []
    minutes = int(sample["transport_minutes"])
    sample_type = sample.get("sample_type", "Unbekannt")

    thresholds, used_fallback = get_rules_for_sample(sample_type, rules)
    rule_source = "Standard-Fallback" if used_fallback else sample_type

    min_temp = thresholds["min_temp_c"]
    max_temp = thresholds["max_temp_c"]
    crit_min_temp = thresholds["critical_min_temp_c"]
    crit_max_temp = thresholds["critical_max_temp_c"]
    max_minutes = thresholds["max_transport_minutes"]
    max_excursion = thresholds.get("max_excursion_minutes", 15)

    readings = sample.get("readings") or [
        {"timestamp": None, "temperature_c": float(sample["temperature_c"])}
    ]
    temps = [float(r["temperature_c"]) for r in readings]
    lowest_temp = min(temps)
    highest_temp = max(temps)
    is_series = len(readings) > 1

    if lowest_temp < min_temp:
        excursion_min = _longest_excursion_minutes(readings, lambda t: t < min_temp)
        severity = _classify_severity(
            lowest_temp, crit_min_temp, excursion_min, max_excursion, is_low=True
        )
        duration_info = f" über {excursion_min} Min." if is_series and excursion_min > 0 else ""
        alerts.append(
            {
                "severity": severity,
                "type": "TEMPERATURE_LOW",
                "applied_rule": rule_source,
                "message": (
                    f"Unterkühlung{duration_info} ({lowest_temp} °C - Minimum: {min_temp} °C)"
                ),
            }
        )

    if highest_temp > max_temp:
        excursion_min = _longest_excursion_minutes(readings, lambda t: t > max_temp)
        severity = _classify_severity(
            highest_temp, crit_max_temp, excursion_min, max_excursion, is_low=False
        )
        duration_info = f" über {excursion_min} Min." if is_series and excursion_min > 0 else ""
        alerts.append(
            {
                "severity": severity,
                "type": "TEMPERATURE_HIGH",
                "applied_rule": rule_source,
                "message": (
                    f"Überhitzung{duration_info} ({highest_temp} °C - Maximum: {max_temp} °C)"
                ),
            }
        )

    if minutes > max_minutes:
        alerts.append(
            {
                "severity": "CRITICAL",
                "type": "TRANSPORT_TIMEOUT",
                "applied_rule": rule_source,
                "message": (
                    f"Transportzeit überschritten ({minutes} Min. - "
                    f"Maximum: {max_minutes} Min.)"
                ),
            }
        )

    return alerts


def analyze_samples(
    samples: list[SampleRecord],
    rules: dict[str, ThresholdRule],
) -> tuple[list[AlertRecord], int]:
    """Prüft eine Liste von Proben und gibt ``(alarm_datensätze, auffällige_proben)`` zurück."""
    all_alert_records: list[AlertRecord] = []
    affected_samples = 0

    for sample in samples:
        alerts = analyze_sample(sample, rules)
        if not alerts:
            continue

        affected_samples += 1
        for alert in alerts:
            all_alert_records.append(
                {
                    "sample_id": sample["sample_id"],
                    "sample_type": sample["sample_type"],
                    "origin": sample["origin"],
                    "severity": alert["severity"],
                    "type": alert["type"],
                    "applied_rule": alert["applied_rule"],
                    "message": alert["message"],
                }
            )

    return all_alert_records, affected_samples
