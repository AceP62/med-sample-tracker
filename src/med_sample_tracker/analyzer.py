"""Prüflogik für Einzelmessungen und Temperatur-Zeitreihen."""

from __future__ import annotations

import math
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
                    f"Transportzeit überschritten ({minutes} Min. - Maximum: {max_minutes} Min.)"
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


# Standard-Konstanten für die Mean Kinetic Temperature (USP / ICH Q1A)
DEFAULT_ACTIVATION_ENERGY_J_PER_MOL = 83_144.72  # 83.144 kJ/mol
GAS_CONSTANT_J_PER_MOL_K = 8.314472


def calculate_mkt(
    temperatures_c: list[float],
    activation_energy: float = DEFAULT_ACTIVATION_ENERGY_J_PER_MOL,
) -> float:
    """Berechnet die Mean Kinetic Temperature (MKT) in °C aus einer Temperatur-Liste."""
    if not temperatures_c:
        raise ValueError("Temperaturliste für MKT-Berechnung darf nicht leer sein.")

    factor = activation_energy / GAS_CONSTANT_J_PER_MOL_K
    exp_terms = [math.exp(-factor / (temp_c + 273.15)) for temp_c in temperatures_c]
    mean_exp = sum(exp_terms) / len(exp_terms)
    mkt_kelvin = factor / (-math.log(mean_exp))
    return round(mkt_kelvin - 273.15, 2)


def calculate_series_stats(sample: SampleRecord) -> dict[str, float]:
    """Berechnet Kennzahlen (Min, Max, Durchschnitt, MKT) für eine Probe."""
    readings = sample.get("readings") or [
        {"timestamp": None, "temperature_c": float(sample["temperature_c"])}
    ]
    temps = [float(r["temperature_c"]) for r in readings]

    return {
        "min_temp_c": round(min(temps), 2),
        "max_temp_c": round(max(temps), 2),
        "avg_temp_c": round(sum(temps) / len(temps), 2),
        "mkt_c": calculate_mkt(temps),
    }


def calculate_temperature_trend(
    sample: SampleRecord,
    thresholds: ThresholdRule,
) -> dict[str, float | str | None]:
    """Berechnet die aktuelle Temperatur-Steigungsrate (°C/Min.) und eine Frühwarnung.

    Betrachtet die letzten 2–3 zeitgestempelten Messpunkte einer Zeitreihe.
    Gibt ``slope_c_per_min`` (float), ``direction`` ('rising', 'falling', 'stable')
    und ``warning_message`` (str | None) zurück.
    """
    readings = [r for r in (sample.get("readings") or []) if r.get("timestamp") is not None]
    if len(readings) < 2:
        return {"slope_c_per_min": 0.0, "direction": "stable", "warning_message": None}

    # Die letzten max. 3 Messpunkte für den aktuellen Trend nutzen
    window = readings[-3:]
    dt_first = parse_iso_timestamp(str(window[0]["timestamp"]))
    dt_last = parse_iso_timestamp(str(window[-1]["timestamp"]))
    if dt_first.tzinfo is None:
        dt_first = dt_first.replace(tzinfo=timezone.utc)
    if dt_last.tzinfo is None:
        dt_last = dt_last.replace(tzinfo=timezone.utc)

    minutes = (dt_last - dt_first).total_seconds() / 60
    if minutes <= 0:
        return {"slope_c_per_min": 0.0, "direction": "stable", "warning_message": None}

    temp_first = float(window[0]["temperature_c"])
    temp_last = float(window[-1]["temperature_c"])
    slope = (temp_last - temp_first) / minutes

    if abs(slope) < 0.005:
        direction = "stable"
    elif slope > 0:
        direction = "rising"
    else:
        direction = "falling"

    warning_message: str | None = None
    min_temp = thresholds["min_temp_c"]
    max_temp = thresholds["max_temp_c"]

    # Frühwarnung nur, wenn die Probe aktuell noch IM Normbereich liegt
    if min_temp <= temp_last <= max_temp:
        if slope > 0.01:
            eta_min = round((max_temp - temp_last) / slope)
            if 0 < eta_min <= 60:
                warning_message = (
                    f"Temperatur steigt um {slope:+.3f} °C/Min. – "
                    f"Grenzwert ({max_temp} °C) voraussichtlich in ~{eta_min} Min. erreicht."
                )
        elif slope < -0.01:
            eta_min = round((min_temp - temp_last) / slope)
            if 0 < eta_min <= 60:
                warning_message = (
                    f"Temperatur fällt um {slope:+.3f} °C/Min. – "
                    f"Grenzwert ({min_temp} °C) voraussichtlich in ~{eta_min} Min. erreicht."
                )

    return {
        "slope_c_per_min": round(slope, 3),
        "direction": direction,
        "warning_message": warning_message,
    }
