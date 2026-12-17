"""Typdefinitionen (Data Models) für Proben, Grenzwerte und Alarme."""

from __future__ import annotations

from typing import Literal, NotRequired, TypedDict

Severity = Literal["WARNING", "CRITICAL"]
AlertType = Literal["TEMPERATURE_LOW", "TEMPERATURE_HIGH", "TRANSPORT_TIMEOUT"]


class ThresholdRule(TypedDict):
    """Konfigurierbare Grenzwerte für Temperatur, Transportdauer und Excursion."""

    min_temp_c: float
    max_temp_c: float
    critical_min_temp_c: float
    critical_max_temp_c: float
    max_transport_minutes: int
    max_excursion_minutes: NotRequired[int]


class TemperatureReading(TypedDict):
    """Einzelner Temperatur-Messpunkt innerhalb einer Zeitreihe."""

    timestamp: str | None
    temperature_c: float


class SampleRecord(TypedDict):
    """Normalisierte Darstellung einer medizinischen Transportprobe."""

    sample_id: str
    sample_type: str
    origin: str
    temperature_c: float
    transport_minutes: int
    readings: NotRequired[list[TemperatureReading]]


class Alert(TypedDict):
    """Einzelner Prüfalarm ohne Proben-Kontext."""

    severity: Severity
    type: AlertType
    applied_rule: str
    message: str


class AlertRecord(Alert):
    """Vollständiger Alarm-Eintrag inklusive Proben-Metadaten für Berichte."""

    sample_id: str
    sample_type: str
    origin: str
    