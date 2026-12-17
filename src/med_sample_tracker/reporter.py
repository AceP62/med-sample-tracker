"""Exportfunktionen für Prüfberichte in JSON, CSV und Markdown."""

from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path

from med_sample_tracker.models import AlertRecord

CSV_FIELDNAMES = [
    "sample_id",
    "sample_type",
    "origin",
    "severity",
    "type",
    "applied_rule",
    "message",
]


def export_alerts_to_json(
    alert_records: list[AlertRecord],
    output_path: str | Path,
    source_format: str,
) -> None:
    """Speichert alle erkannten Alarme als strukturiertes JSON-Protokoll."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source_format": source_format,
        "total_alerts": len(alert_records),
        "alerts": alert_records,
    }

    with path.open(mode="w", encoding="utf-8") as json_file:
        json.dump(report, json_file, indent=4, ensure_ascii=False)


def export_alerts_to_csv(
    alert_records: list[AlertRecord],
    output_path: str | Path,
) -> None:
    """Speichert alle erkannten Alarme als CSV-Tabelle."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open(mode="w", encoding="utf-8", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=CSV_FIELDNAMES)
        writer.writeheader()
        writer.writerows(alert_records)


def export_alerts_to_markdown(
    alert_records: list[AlertRecord],
    output_path: str | Path,
    source_format: str,
    total_samples: int,
    affected_samples: int,
) -> None:
    """Erstellt einen kompakten Prüfbericht im Markdown-Format."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%d.%m.%Y %H:%M")
    lines = [
        f"# Med-Sample-Tracker Prüfbericht ({timestamp})",
        "",
        f"- **Quelle:** {source_format}",
        f"- **Geprüfte Proben:** {total_samples}",
        f"- **Auffällige Proben:** {affected_samples}",
        f"- **Gesamtzahl Alarme:** {len(alert_records)}",
        "",
    ]

    if not alert_records:
        lines.append("Alle Proben liegen im definierten Normbereich.")
    else:
        lines.extend(
            [
                "| Probe | Typ | Herkunft | Schweregrad | Alarmtyp | Regel | Meldung |",
                "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for rec in alert_records:
            lines.append(
                f"| `{rec['sample_id']}` | {rec['sample_type']} | {rec['origin']} "
                f"| **{rec['severity']}** | `{rec['type']}` | {rec['applied_rule']} "
                f"| {rec['message']} |"
            )

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def export_report(
    alert_records: list[AlertRecord],
    output_path: str | Path,
    report_format: str,
    source_format: str,
    total_samples: int,
    affected_samples: int,
) -> None:
    """Wählt den passenden Exporter anhand des gewünschten Formats."""
    fmt = report_format.lower()
    if fmt == "json":
        export_alerts_to_json(alert_records, output_path, source_format)
    elif fmt == "csv":
        export_alerts_to_csv(alert_records, output_path)
    elif fmt == "md":
        export_alerts_to_markdown(
            alert_records, output_path, source_format, total_samples, affected_samples
        )
    else:
        raise ValueError(f"Unbekanntes Exportformat '{report_format}'. Erlaubt: json, csv, md.")
