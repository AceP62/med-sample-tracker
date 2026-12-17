"""Interaktives Streamlit-Dashboard für den Med-Sample-Tracker."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

from med_sample_tracker.analyzer import analyze_sample, analyze_samples
from med_sample_tracker.parsers import load_samples
from med_sample_tracker.rules import get_rules_for_sample, load_rules

st.set_page_config(
    page_title="Med-Sample-Tracker Dashboard",
    page_icon="🩺",
    layout="wide",
)


def main() -> None:
    st.title("🩺 Med-Sample-Tracker Dashboard")
    st.caption(
        "Automatisierte Kühlketten-Überwachung für medizinische Proben "
        "(CSV & HL7 FHIR R4 – Einzelmessungen & Zeitreihen)"
    )

    # Sidebar: Datenquelle & Regelwerk
    st.sidebar.header("⚙️ Konfiguration")
    rules_path = st.sidebar.text_input("Pfad zur Regeldatei", value="data/rules.json")
    rules = load_rules(rules_path)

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

    # Analyse ausführen
    alert_records, affected_samples = analyze_samples(samples, rules)
    critical_count = sum(1 for a in alert_records if a["severity"] == "CRITICAL")
    warning_count = sum(1 for a in alert_records if a["severity"] == "WARNING")

    # KPI-Karten
    st.markdown(f"**Erkanntes Format:** `{source_format}`")
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Geprüfte Proben", len(samples))
    col2.metric("Auffällige Proben", affected_samples)
    col3.metric("Kritische Alarme", critical_count)
    col4.metric("Warnungen", warning_count)

    st.divider()

    # Übersichtstabelle aller Alarme
    st.subheader("📋 Prüfbericht & Alarme")
    if not alert_records:
        st.success("Alle Proben liegen vollständig im definierten Normbereich.")
    else:
        df_alerts = pd.DataFrame(alert_records)

        def color_severity(val: str) -> str:
            if val == "CRITICAL":
                return "background-color: #ffcccc; color: #900000; font-weight: bold;"
            if val == "WARNING":
                return "background-color: #fff3cd; color: #856404; font-weight: bold;"
            return ""

        styled_df = df_alerts.style.map(color_severity, subset=["severity"])
        st.dataframe(styled_df, use_container_width=True, hide_index=True)

    st.divider()

    # Temperatur-Kurve für einzelne Probe
    st.subheader("📈 Temperatur-Verlauf & Grenzwerte")
    sample_ids = [s["sample_id"] for s in samples]
    if not sample_ids:
        st.info("Keine Proben zum Anzeigen vorhanden.")
        return

    selected_id = st.selectbox("Probe auswählen", options=sample_ids)
    selected_sample = next(s for s in samples if s["sample_id"] == selected_id)
    thresholds, used_fallback = get_rules_for_sample(selected_sample["sample_type"], rules)

    meta_col1, meta_col2, meta_col3 = st.columns(3)
    meta_col1.write(f"**Typ:** {selected_sample['sample_type']}")
    meta_col2.write(f"**Herkunft:** {selected_sample['origin']}")
    meta_col3.write(
        f"**Transportdauer:** {selected_sample['transport_minutes']} Min. "
        f"({'Fallback' if used_fallback else 'Regel aktiv'})"
    )

    # Zeitreihe für das Liniendiagramm aufbereiten
    readings = selected_sample.get("readings") or [
        {"timestamp": "Messpunkt 1", "temperature_c": selected_sample["temperature_c"]}
    ]

    chart_rows = []
    for idx, reading in enumerate(readings, start=1):
        label = reading.get("timestamp") or f"Messpunkt {idx}"
        chart_rows.append(
            {
                "Zeitpunkt": label,
                "Temperatur (°C)": float(reading["temperature_c"]),
                "Minimum (°C)": thresholds["min_temp_c"],
                "Maximum (°C)": thresholds["max_temp_c"],
            }
        )

    df_chart = pd.DataFrame(chart_rows).set_index("Zeitpunkt")

    if len(readings) > 1:
        st.line_chart(
            df_chart,
            color=["#1f77b4", "#2ca02c", "#d62728"],
        )
    else:
        st.bar_chart(df_chart[["Temperatur (°C)"]])
        st.caption(
            f"Einzelmessung – Normbereich: {thresholds['min_temp_c']} °C "
            f"bis {thresholds['max_temp_c']} °C"
        )

    # Detail-Alarme für genau diese Probe
    sample_alerts = analyze_sample(selected_sample, rules)
    if sample_alerts:
        for alert in sample_alerts:
            if alert["severity"] == "CRITICAL":
                st.error(f"**CRITICAL:** {alert['message']}")
            else:
                st.warning(f"**WARNING:** {alert['message']}")
    else:
        st.success("Diese Probe weist keine Grenzwert-Überschreitungen auf.")


if __name__ == "__main__":
    main()
    