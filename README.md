# Med-Sample-Tracker

![CI](https://github.com/AceP62/med-sample-tracker/actions/workflows/ci.yml/badge.svg)
![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)
![FHIR](https://img.shields.io/badge/HL7%20FHIR-R4-orange.svg)
![License](https://img.shields.io/badge/license-MIT-green.svg)

Ein leichtgewichtiges, modulares Python-CLI-Tool zur automatisierten Überwachung von **Kühlketten- und Transportparametern** medizinischer Proben – unterstützt sowohl **CSV** als auch **HL7 FHIR R4 Bundles**.

> **Hinweis:** Alle enthaltenen Datensätze (`data/fhir_bundle.json`, `data/samples.csv`) sind **rein synthetisch** und enthalten keinerlei personenbezogene Patientendaten.

## Hintergrund & eHealth-Relevanz
In der medizinischen Labordiagnostik und Telemedizin entscheidet die lückenlose Einhaltung von Transportparametern (z. B. Temperaturbereiche für Vollblut, Serum oder tiefgefrorenes Plasma sowie maximale Transportzeiten) über die Verwertbarkeit der Proben.  
Dieses Projekt demonstriert:
- Verarbeitung standardisierter Gesundheitsdaten (**HL7 FHIR R4**: `Specimen` & `Observation` mit LOINC `60832-3`)
- Konfigurierbare, probenspezifische Regelwerke mit `WARNING`- und `CRITICAL`-Eskalationsstufen
- Saubere Softwarearchitektur im Python-`src`-Layout ohne externe Laufzeit-Abhängigkeiten

## Architektur
```text
data/ (CSV / FHIR R4 JSON) ──► parsers.py ──► analyzer.py ◄── rules.py (rules.json)
                                                   │
                                                   ▼
                                              reporter.py ──► JSON / CSV / Markdown
                                              