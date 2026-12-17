"""Laden, Normalisieren und Zuordnen probenspezifischer Kühlketten-Regeln."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from med_sample_tracker.models import ThresholdRule

logger = logging.getLogger(__name__)

HARDCODED_FALLBACK_RULES: ThresholdRule = {
    "min_temp_c": 2.0,
    "max_temp_c": 8.0,
    "critical_min_temp_c": 1.0,
    "critical_max_temp_c": 10.0,
    "max_transport_minutes": 120,
    "max_excursion_minutes": 15,
}


def load_rules(rules_path: str | Path = "data/rules.json") -> dict[str, ThresholdRule]:
    """Lädt die Regelkonfiguration aus einer JSON-Datei und normalisiert die Schlüssel."""
    path = Path(rules_path)
    if not path.exists():
        logger.warning(
            "Regeldatei '%s' nicht gefunden. Verwende eingebaute Standardwerte.",
            rules_path,
        )
        return {"default": HARDCODED_FALLBACK_RULES.copy()}

    with path.open(mode="r", encoding="utf-8") as file:
        raw_rules: dict[str, ThresholdRule] = json.load(file)

    normalized_rules: dict[str, ThresholdRule] = {
        sample_type.strip().lower(): config for sample_type, config in raw_rules.items()
    }

    if "default" not in normalized_rules:
        logger.warning(
            "Kein 'default'-Eintrag in '%s' gefunden. Ergänze Fallback-Werte.",
            rules_path,
        )
        normalized_rules["default"] = HARDCODED_FALLBACK_RULES.copy()

    return normalized_rules


def get_rules_for_sample(
    sample_type: str,
    rules: dict[str, ThresholdRule],
) -> tuple[ThresholdRule, bool]:
    """Ermittelt die passenden Grenzwerte für einen Probentyp.

    Gibt ein Tupel ``(regelwerk, used_fallback)`` zurück.
    """
    key = (sample_type or "").strip().lower()
    default_rule: ThresholdRule = {
        **HARDCODED_FALLBACK_RULES,
        **rules.get("default", {}),
    }  # type: ignore[assignment]

    if key in rules and key != "default":
        merged_rule: ThresholdRule = {**default_rule, **rules[key]}  # type: ignore[assignment]
        return merged_rule, False

    return default_rule, True
