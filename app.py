"""Interaktives Streamlit-Dashboard für den Med-Sample-Tracker."""

from __future__ import annotations

import json
import tempfile
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from med_sample_tracker.analyzer import (
    analyze_sample,
    analyze_samples,
    calculate_series_stats,
    calculate_temperature_trend,
)
from med_sample_tracker.parsers import load_samples
from med_sample_tracker.rules import get_rules_for_sample, load_rules

st.set_page_config(
    page_title="Med-Sample-Tracker Dashboard",
    page_icon="🩺",
    layout="wide",
)


def _short_time(timestamp: str | None, fallback_index: int) -> str:
    """Kürzt ISO-8601-Zeitstempel auf 'HH:MM' für kompakte Chart-Achsen."""
    if not timestamp:
        return f"#{fallback_index}"
    if "T" in timestamp:
        return timestamp.split("T")[1][:5]
    return timestamp


def _build_markdown_report(
    alert_records: list[dict],
    source_format: str,
    total_samples: int,
    affected_samples: int,
) -> str:
    """Erstellt einen kompakten Markdown-Prüfbericht für den Download-Button."""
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

    return "\n".join(lines) + "\n"


def _color_severity(val: str) -> str:
    """Färbt Schweregrad-Zellen in DataFrames ein."""
    if val in ("CRITICAL", "ALARM"):
        return "background-color: #ffcccc; color: #900000; font-weight: bold;"
    if val == "WARNING":
        return "background-color: #fff3cd; color: #856404; font-weight: bold;"
    if val == "OK":
        return "background-color: #d4edda; color: #155724; font-weight: bold;"
    return ""


def _apply_what_if_rules(
    base_rules: dict,
    override_active: bool,
    min_temp: float,
    max_temp: float,
    max_excursion: int,
) -> dict:
    """Überschreibt die Regelwerte temporär, falls What-If-Simulation aktiv ist."""
    if not override_active:
        return base_rules

    updated = {}
    for key, cfg in base_rules.items():
        new_cfg = dict(cfg)
        new_cfg["min_temp_c"] = min_temp
        new_cfg["max_temp_c"] = max_temp
        new_cfg["max_excursion_minutes"] = max_excursion
        updated[key] = new_cfg
    return updated


def main() -> None:
    st.title("🩺 Med-Sample-Tracker Dashboard")
    st.caption(
        "Automatisierte Kühlketten-Überwachung für medizinische Proben "
        "(CSV & HL7 FHIR R4 – Einzelmessungen, Zeitreihen & MKT)"
    )

    # Sidebar: Datenquelle & Regelwerk
    st.sidebar.header("⚙️ Konfiguration")
    rules_path = st.sidebar.text_input("Pfad zur Regeldatei", value="data/rules.json")
    base_rules = load_rules(rules_path)

    source_mode = st.sidebar.radio(
        "Datenquelle wählen",
        options=["Beispieldatei (lokal)", "Datei hochladen (Drag & Drop)"],
    )

    samples = []
    source_format = ""

    if source_mode == "Beispieldatei (lokal)":
        default_files = [
            "data/fhir_timeseries_bundle.json",
            "data/fhir_bundle.json",
            "data/samples.csv",
        ]
        available = [f for f in default_files if Path(f).exists()]
        if not available:
            st.warning("Keine Beispieldateien im Ordner `data/` gefunden.")
            return

        selected_file = st.sidebar.selectbox("Beispieldatensatz", options=available)
        samples, source_format = load_samples(selected_file)
    else:
        uploaded = st.sidebar.file_uploader(
            "FHIR-JSON oder CSV hochladen",
            type=["json", "csv"],
        )
        if not uploaded:
            st.info("Bitte lade links eine `.json`- oder `.csv`-Datei hoch.")
            return

        suffix = Path(uploaded.name).suffix
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp.write(uploaded.getbuffer())
            tmp_path = Path(tmp.name)

        try:
            samples, source_format = load_samples(tmp_path)
        finally:
            tmp_path.unlink(missing_ok=True)

    # What-If-Simulation
    st.sidebar.divider()
    st.sidebar.subheader("🧪 What-If-Simulation")
    override_active = st.sidebar.checkbox("Grenzwerte live überschreiben", value=False)
    sim_min = st.sidebar.slider(
        "Min. Temperatur (°C)", -40.0, 10.0, 2.0, 0.5, disabled=not override_active
    )
    sim_max = st.sidebar.slider(
        "Max. Temperatur (°C)", -10.0, 25.0, 8.0, 0.5, disabled=not override_active
    )
    sim_exc = st.sidebar.slider(
        "Max. Excursion-Dauer (Min.)", 5, 60, 15, 5, disabled=not override_active
    )
    rules = _apply_what_if_rules(base_rules, override_active, sim_min, sim_max, sim_exc)

    # Analyse ausführen
    alert_records, affected_samples = analyze_samples(samples, rules)
    critical_count = sum(1 for a in alert_records if a["severity"] == "CRITICAL")
    warning_count = sum(1 for a in alert_records if a["severity"] == "WARNING")

    # KPI-Karten (immer sichtbar)
    st.markdown(
        f"**Erkanntes Format:** `{source_format}`"
        + (" &nbsp;|&nbsp; 🧪 *What-If-Regeln aktiv*" if override_active else "")
    )
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Geprüfte Proben", len(samples))
    col2.metric("Auffällige Proben", affected_samples)
    col3.metric("Kritische Alarme", critical_count)
    col4.metric("Warnungen", warning_count)

    # Tabs
    tab_overview, tab_detail, tab_compare = st.tabs(
        ["📋 Übersicht & Alarme", "📈 Proben-Detail & Kurve", "📊 Proben-Vergleich"]
    )

    # ------------------------------------------------------------------
    # TAB 1: Übersicht & Alarme
    # ------------------------------------------------------------------
    with tab_overview:
        st.subheader("Prüfbericht & Alarme")
        if not alert_records:
            st.success("Alle Proben liegen vollständig im definierten Normbereich.")
        else:
            df_alerts = pd.DataFrame(alert_records)
            styled_alerts = df_alerts.style.map(_color_severity, subset=["severity"])
            st.dataframe(
                styled_alerts,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "sample_id": st.column_config.TextColumn("Probe", width="small"),
                    "sample_type": st.column_config.TextColumn("Typ", width="small"),
                    "origin": st.column_config.TextColumn("Herkunft", width="medium"),
                    "severity": st.column_config.TextColumn("Schweregrad", width="small"),
                    "type": st.column_config.TextColumn("Alarmtyp", width="medium"),
                    "applied_rule": st.column_config.TextColumn("Regel", width="small"),
                    "message": st.column_config.TextColumn("Meldung", width="large"),
                },
            )

            # Download-Buttons
            dl_c1, dl_c2, dl_c3 = st.columns(3)
            json_payload = json.dumps(
                {
                    "generated_at": datetime.now().isoformat(timespec="seconds"),
                    "source_format": source_format,
                    "total_alerts": len(alert_records),
                    "alerts": alert_records,
                },
                indent=4,
                ensure_ascii=False,
            )
            dl_c1.download_button(
                "⬇️ Bericht als JSON",
                data=json_payload,
                file_name="alerts.json",
                mime="application/json",
                use_container_width=True,
            )
            dl_c2.download_button(
                "⬇️ Bericht als CSV",
                data=df_alerts.to_csv(index=False).encode("utf-8"),
                file_name="alerts.csv",
                mime="text/csv",
                use_container_width=True,
            )
            md_payload = _build_markdown_report(
                alert_records, source_format, len(samples), affected_samples
            )
            dl_c3.download_button(
                "⬇️ Bericht als Markdown",
                data=md_payload,
                file_name="report.md",
                mime="text/markdown",
                use_container_width=True,
            )

        st.divider()
        st.subheader("Alle geprüften Proben")
        summary_rows = []
        for s in samples:
            s_alerts = analyze_sample(s, rules)
            stats = calculate_series_stats(s)
            if any(a["severity"] == "CRITICAL" for a in s_alerts):
                status = "CRITICAL"
            elif s_alerts:
                status = "WARNING"
            else:
                status = "OK"

            summary_rows.append(
                {
                    "Probe": s["sample_id"],
                    "Typ": s["sample_type"],
                    "Herkunft": s["origin"],
                    "Status": status,
                    "Dauer (Min.)": s["transport_minutes"],
                    "Min (°C)": stats["min_temp_c"],
                    "Max (°C)": stats["max_temp_c"],
                    "Ø (°C)": stats["avg_temp_c"],
                    "MKT (°C)": stats["mkt_c"],
                }
            )

        if summary_rows:
            df_summary = pd.DataFrame(summary_rows)
            styled_summary = df_summary.style.map(_color_severity, subset=["Status"])
            st.dataframe(styled_summary, use_container_width=True, hide_index=True)

    # ------------------------------------------------------------------
    # TAB 2: Proben-Detail & Kurve
    # ------------------------------------------------------------------
    with tab_detail:
        sample_ids = [s["sample_id"] for s in samples]
        if not sample_ids:
            st.info("Keine Proben zum Anzeigen vorhanden.")
            return

        # Erste auffällige Probe vorauswählen (damit man direkt eine relevante Kurve sieht)
        default_index = 0
        if alert_records:
            first_alert_id = alert_records[0]["sample_id"]
            if first_alert_id in sample_ids:
                default_index = sample_ids.index(first_alert_id)

        selected_id = st.selectbox("Probe auswählen", options=sample_ids, index=default_index)
        selected_sample = next(s for s in samples if s["sample_id"] == selected_id)
        thresholds, used_fallback = get_rules_for_sample(selected_sample["sample_type"], rules)

        meta_col1, meta_col2, meta_col3 = st.columns(3)
        meta_col1.write(f"**Typ:** {selected_sample['sample_type']}")
        meta_col2.write(f"**Herkunft:** {selected_sample['origin']}")
        meta_col3.write(
            f"**Transportdauer:** {selected_sample['transport_minutes']} Min. "
            f"({'Fallback' if used_fallback else 'Regel aktiv'})"
        )

        stats = calculate_series_stats(selected_sample)
        stat_c1, stat_c2, stat_c3, stat_c4 = st.columns(4)
        stat_c1.metric("Minimum", f"{stats['min_temp_c']:.2f} °C")
        stat_c2.metric("Maximum", f"{stats['max_temp_c']:.2f} °C")
        stat_c3.metric("Durchschnitt", f"{stats['avg_temp_c']:.2f} °C")
        stat_c4.metric(
            "MKT (kinetisch)",
            f"{stats['mkt_c']:.2f} °C",
            delta=f"{stats['mkt_c'] - stats['avg_temp_c']:+.2f} °C vs. Ø",
            delta_color="inverse",
        )

        readings = selected_sample.get("readings") or [
            {"timestamp": None, "temperature_c": selected_sample["temperature_c"]}
        ]

        chart_rows = []
        raw_rows = []
        for idx, reading in enumerate(readings, start=1):
            ts = reading.get("timestamp")
            temp = float(reading["temperature_c"])
            chart_rows.append(
                {
                    "Uhrzeit": _short_time(ts, idx),
                    "Temperatur (°C)": temp,
                    "Minimum (°C)": thresholds["min_temp_c"],
                    "Maximum (°C)": thresholds["max_temp_c"],
                }
            )
            raw_rows.append(
                {
                    "#": idx,
                    "Zeitstempel": ts or "Einzelmessung",
                    "Temperatur (°C)": temp,
                }
            )

        df_chart = pd.DataFrame(chart_rows).set_index("Uhrzeit")
        if len(readings) > 1:
            st.line_chart(df_chart, color=["#1f77b4", "#2ca02c", "#d62728"])
        else:
            st.bar_chart(df_chart, color=["#1f77b4", "#2ca02c", "#d62728"])
            st.caption(
                f"Einzelmessung – Normbereich: {thresholds['min_temp_c']} °C "
                f"bis {thresholds['max_temp_c']} °C"
            )

        sample_alerts = analyze_sample(selected_sample, rules)
        if sample_alerts:
            for alert in sample_alerts:
                if alert["severity"] == "CRITICAL":
                    st.error(f"**CRITICAL:** {alert['message']}")
                else:
                    st.warning(f"**WARNING:** {alert['message']}")
        else:
            st.success("Diese Probe weist keine Grenzwert-Überschreitungen auf.")

# Trend-Analyse & Frühwarnung (immer sichtbar)
        trend = calculate_temperature_trend(selected_sample, thresholds)
        if trend["warning_message"]:
            st.info(f"⏳ **Trend-Frühwarnung:** {trend['warning_message']}")
        elif sample_alerts:
            arrow = "↗️" if trend["direction"] == "rising" else (
                "↘️" if trend["direction"] == "falling" else "➡️"
            )
            st.warning(
                f"{arrow} **Aktueller Trend:** {trend['slope_c_per_min']:+.3f} °C/Min. "
                "(Grenzwert bereits überschritten)"
            )
        else:
            st.success(
                f"✅ **Trend:** Alles in Ordnung "
                f"({trend['slope_c_per_min']:+.3f} °C/Min.)."
            )

        with st.expander("🔍 Rohdaten der Messpunkte anzeigen"):
            st.dataframe(pd.DataFrame(raw_rows), use_container_width=True, hide_index=True)

    # ------------------------------------------------------------------
    # TAB 3: Proben-Vergleich (Multi-Proben-Feature)
    # ------------------------------------------------------------------
    with tab_compare:
        st.subheader("Multi-Proben-Vergleich")

        # Status pro Probe ermitteln (für Filter)
        sample_status_map: dict[str, str] = {}
        for s in samples:
            s_alerts = analyze_sample(s, rules)
            if any(a["severity"] == "CRITICAL" for a in s_alerts):
                sample_status_map[s["sample_id"]] = "CRITICAL"
            elif s_alerts:
                sample_status_map[s["sample_id"]] = "WARNING"
            else:
                sample_status_map[s["sample_id"]] = "OK"

        filter_c1, filter_c2 = st.columns([1, 2])
        selected_statuses = filter_c1.multiselect(
            "Nach Status filtern",
            options=["CRITICAL", "WARNING", "OK"],
            default=["CRITICAL", "WARNING", "OK"],
        )

        available_ids = [
            s["sample_id"]
            for s in samples
            if sample_status_map[s["sample_id"]] in selected_statuses
        ]

        # Standardmäßig alle Proben im Filter außer Tiefkühl-Plasma auswählen,
        # damit die Skala von 0–12 °C nicht durch -22 °C gestaucht wird.
        default_selected = [
            s["sample_id"]
            for s in samples
            if s["sample_id"] in available_ids and s["sample_type"].lower() != "plasma"
        ] or available_ids

        selected_compare_ids = filter_c2.multiselect(
            "Proben zum Vergleich auswählen",
            options=available_ids,
            default=default_selected,
        )

        if not selected_compare_ids:
            st.info("Bitte wähle mindestens eine Probe für den Vergleich aus.")
        else:
            series_map: dict[str, dict[str, float]] = {}
            compare_rows = []
            for s in samples:
                if s["sample_id"] not in selected_compare_ids:
                    continue
                s_readings = s.get("readings") or [
                    {"timestamp": None, "temperature_c": s["temperature_c"]}
                ]
                label = f"{s['sample_id']} ({s['sample_type']})"
                series_map[label] = {
                    _short_time(r.get("timestamp"), idx): float(r["temperature_c"])
                    for idx, r in enumerate(s_readings, start=1)
                }
                s_stats = calculate_series_stats(s)
                compare_rows.append(
                    {
                        "Probe": s["sample_id"],
                        "Typ": s["sample_type"],
                        "Status": sample_status_map[s["sample_id"]],
                        "Min (°C)": s_stats["min_temp_c"],
                        "Max (°C)": s_stats["max_temp_c"],
                        "Ø (°C)": s_stats["avg_temp_c"],
                        "MKT (°C)": s_stats["mkt_c"],
                    }
                )

            df_compare = pd.DataFrame(series_map).sort_index()
            st.line_chart(df_compare)

            st.caption(
                "Tipp: Tiefkühl-Proben (z. B. Plasma bei -22 °C) können oben im Filter "
                "einzeln dazugewählt werden, damit die Skala der Kühlproben (2–8 °C) " \
                "gut lesbar bleibt."
            )

            df_compare_table = pd.DataFrame(compare_rows)
            styled_compare = df_compare_table.style.map(_color_severity, subset=["Status"])
            st.dataframe(styled_compare, use_container_width=True, hide_index=True)

        st.divider()
        st.subheader("Alarme nach Herkunftsort & Schweregrad")
        if not alert_records:
            st.info("Keine Alarme für eine Auswertung vorhanden.")
        else:
            df_origin = pd.DataFrame(alert_records).pivot_table(
                index="origin",
                columns="severity",
                aggfunc="size",
                fill_value=0,
            )
            # Sicherstellen, dass beide Spalten existieren (für stabile Farben)
            for col in ("WARNING", "CRITICAL"):
                if col not in df_origin.columns:
                    df_origin[col] = 0
            df_origin = df_origin[["WARNING", "CRITICAL"]]

            st.bar_chart(
                df_origin,
                horizontal=True,
                color=["#f0ad4e", "#d9534f"],
                height=260,
            )


if __name__ == "__main__":
    main()
