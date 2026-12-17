"""Command-Line-Interface (CLI) für den Med-Sample-Tracker."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence

from med_sample_tracker.analyzer import analyze_samples
from med_sample_tracker.parsers import load_samples
from med_sample_tracker.reporter import export_report
from med_sample_tracker.rules import load_rules

logger = logging.getLogger("med_sample_tracker")


def build_parser() -> argparse.ArgumentParser:
    """Erstellt den argparse-Parser für die Kommandozeilensteuerung."""
    parser = argparse.ArgumentParser(
        prog="med-tracker",
        description=(
            "Überwacht Kühlketten- und Transportparameter medizinischer Proben "
            "(CSV & HL7 FHIR R4) und exportiert strukturierte Alarmberichte."
        ),
    )
    parser.add_argument(
        "-i",
        "--input",
        required=True,
        help="Pfad zur Eingabedatei (.json für HL7 FHIR R4 Bundle oder .csv).",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="alerts.json",
        help="Zielpfad für den generierten Prüfbericht (Standard: alerts.json).",
    )
    parser.add_argument(
        "-r",
        "--rules",
        default="data/rules.json",
        help="Pfad zur Regelkonfiguration im JSON-Format (Standard: data/rules.json).",
    )
    parser.add_argument(
        "-f",
        "--format",
        choices=["json", "csv", "md"],
        default="json",
        help="Ausgabeformat des Prüfberichts: json, csv oder md (Standard: json).",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Aktiviert detaillierte Debug-Ausgaben im Log.",
    )
    return parser


def configure_logging(verbose: bool = False) -> None:
    """Konfiguriert das zentrale Logging-Format."""
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(levelname)-8s | %(message)s",
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Einstiegspunkt für das CLI-Tool ``med-tracker``."""
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(verbose=args.verbose)

    try:
        rules = load_rules(args.rules)
        samples, source_format = load_samples(args.input)
        logger.info("Eingabeformat erkannt: %s (%d Proben)", source_format, len(samples))

        alert_records, affected_samples = analyze_samples(samples, rules)

        for alert in alert_records:
            logger.warning(
                "[%s] Probe %s (%s): %s",
                alert["severity"],
                alert["sample_id"],
                alert["applied_rule"],
                alert["message"],
            )

        export_report(
            alert_records=alert_records,
            output_path=args.output,
            report_format=args.format,
            source_format=source_format,
            total_samples=len(samples),
            affected_samples=affected_samples,
        )

        logger.info(
            "Zusammenfassung: %d Proben geprüft | %d auffällige Proben | %d Alarme",
            len(samples),
            affected_samples,
            len(alert_records),
        )
        logger.info("Bericht gespeichert unter: %s", args.output)
        return 0

    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        logger.error("Fehler bei der Verarbeitung: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
