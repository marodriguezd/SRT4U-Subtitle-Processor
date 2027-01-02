<div align="center">
  <img src="assets/icon.png" alt="SRT4U-Logo" height="96" />
</div>

# SRT4U - Subtitle Processor

[![License: GPL-3.0-only](https://img.shields.io/badge/License-GPL--3.0--only-blue.svg)](LICENSE)
[![Python: 3.14+](https://img.shields.io/badge/Python-3.14+-3776AB.svg?logo=python&logoColor=white)](https://python.org)
[![PyQt6](https://img.shields.io/badge/GUI-PyQt6-41CD52.svg?logo=qt&logoColor=white)](https://pypi.org/project/PyQt6/)
[![Platforms](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey.svg)]

[**English**](README.md) | [**Español**](README_ES.md) | **Deutsch** | [**Français**](README_FR.md) | [**Italiano**](README_IT.md) | [**中文**](README_ZH.md)

Desktop-App zum Übersetzen, Bearbeiten, Bereinigen und Konvertieren von Untertiteldateien (`.srt`, `.vtt`, `.ass`/`.ssa`, `.txt`) mit einem echtzeit-synchronisierten Videoplayer und direktem Video-Burn-in-Export.

Aktuelles Release: **[v1.2.0](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/tag/v1.2.0)** (Latest). Details siehe [RELEASE_NOTES.md](RELEASE_NOTES.md).

![SRT4U-Vorschau](assets/preview_en.png)

![Burn-in-Dialog](assets/burn_en_light.png)

![Pipeline-Seite](assets/pipeline_en_light.png)

## Zwei Wege, SRT4U auszuführen

SRT4U ist eine Anwendung mit zwei unterstützten Ausführungswegen.
Sie unterscheiden sich darin, was du installierst und wie der
Untertitel-Kern (Parsing, Bereinigung, QA, Analytik) ausgeführt
wird — niemals im Ergebnis.

### Weg A — Reines Python

Klone das Repository und führe alles über Python aus. Es wird
nichts kompiliert: `uv sync`, fertig.

- **Was du bekommst:** die komplette Anwendung — GUI, CLI,
  REST-API, Übersetzung, Transkription, Pipeline — wobei der
  Untertitel-Kern von der Python-Implementierung berechnet wird.
- **Was du brauchst:** Python 3.14+ und `uv`. Sonst nichts.
- **Gut zu wissen:** FFmpeg wird nur für den Video-Burn-in
  (und die Video-Werkzeuge) gebraucht; alles andere läuft auch
  ohne. Das optionale Extra `api` installierst du nur, wenn
  du die REST-API brauchst; die Transkription braucht kein Extra.
- **Ideal für:** SRT4U ausprobieren, Beitragen, den Code lesen
  oder von ihm lernen, und jede Umgebung, in der Kompilieren
  keine Option ist.

### Weg B — Kompiliert (das „Sandwich")

Dieselbe Python-Oberfläche, aber der Untertitel-Kern läuft auf
einer kompilierten nativen Engine — der Geschwindigkeit wegen.
Die Zulassungshürde der Engine ist Byte-für-Byte-Parität mit
der Python-Implementierung, und fehlt die Engine-Datei,
berechnet die Python-Implementierung dasselbe Ergebnis — die
Engine ist eine Optimierung, niemals eine Voraussetzung.

- **Linux und macOS:** Die Engine ist in
  [Blood](https://blood-lang.org) geschrieben und wird aus den
  Quellen in `engine/` mit einem einzigen Befehl gebaut (siehe
  Rezept). Sie bedient derzeit Verarbeitungsläufe ohne
  Übersetzung für `.srt`-, `.vtt`-, `.ass`- und `.txt`-Dateien;
  Übersetzungsläufe laufen weiterhin über den Python-Weg.
- **Windows:** Die Engine ist ein Rust-Zwilling der
  Blood-Engine, gebunden an denselben Vertrag und dieselbe
  Paritätshürde, und wird aus den Quellen in `engine-rs/` mit
  einem einzigen Befehl gebaut (siehe Rezept). Der
  Windows-Build packt ihn in die ausführbare Datei, sodass
  das `.msi`-Installationsprogramm das vollständige Sandwich
  ist.
- **Was du brauchst:** alles aus Weg A, plus die
  Engine-Toolchain — Blood unter Linux und macOS, Rust unter
  Windows (fixierte Version; ein Installationsbefehl im
  Rezept).
- **Ideal für:** große Dateien und Stapelverarbeitung unter
  Linux, macOS und Windows, schon heute.

### Das Build-Rezept

Ein einziges Rezept baut beide Wege auf jedem Betriebssystem:
**[BUILDING.md](BUILDING.md)** — Voraussetzungen pro Weg, die
nummerierten Schritte, wie die Engine gebaut wird und wie das
Ergebnis verifiziert wird. Der Abschnitt
[Installation & Ausführung](#installation--ausführung) weiter
unten führt Weg A im Detail aus.

## Funktionen

- Mehrsprachige Oberfläche (i18n):
  - Automatische Systemspracherkennung beim Start via `QLocale`.
  - Live-Sprachwechsel zur Laufzeit ohne App-Neustart.
  - 6 unterstützte Sprachen: Englisch (`en`), Spanisch (`es`), Deutsch (`de`), Italienisch (`it`), Französisch (`fr`) und vereinfachtes Chinesisch (`zh-CN`).
  - Dualer Zugang: Schnellumschalter in der oberen Leiste und persistente Auswahl in den Einstellungen.
- Video-Burn-In (Hardsub-Export):
  - Bettet Untertitel permanent in Videodateien ein (`.mp4`, `.mkv`, `.webm` usw.).
  - Visuelle Anpassung: Schriftgröße, Farbe (Weiß, Gelb, Cyan) und Leseboxen (halbtransparent, solide oder keine — nur Textkontur, keine Box).
  - Adaptives Auflösungsrendering: Untertitel skalieren proportional zur Videohöhe (von 480p bis 4K und vertikale Reels/TikTok).
  - Automatischer Überlappungsbereiniger: Verhindert, dass sich überlappende Untertitel-Timecodes auf dem Bildschirm überlagern.
  - Echtzeit-Fortschrittsmodal mit Kodiergeschwindigkeit (x), verstrichener Zeit und ETA.
- Interaktives Übersetzungsstudio:
  - Live-Seite-an-Seite-Karteneditor zur zeilenweisen Prüfung und Verfeinerung von Übersetzungen.
  - Synchronisiert mit dem eingebauten Videoplayer (jeden Untertitel anklicken, um zu diesem Videoframe zu springen).
  - Cues sofort suchen und filtern.
- Übersetzungs-Engines:
  - Marian (lokal): opus-mt-Modelle mit CTranslate2-Inferenz auf Ihrem eigenen Rechner; das Modell für jedes Sprachpaar wird beim ersten Einsatz heruntergeladen. Keine Konten, keine API-Schlüssel, nichts verlässt den Rechner.
- Automatisierter Bereiniger: Entfernt Telegram-Kanäle (`t.me`), URLs, Fansub-Credits, Werbung und musikalische Marker (`♪`), wobei gültige Dialoge und Formatierungstags (`<i>`, `<b>`, ASS-Stile) erhalten bleiben.
- Formatkonverter: Bidirektionale Konvertierung zwischen `.srt`, `.vtt`, `.ass` und Klartext-`.txt`.
- Batch-Verarbeitung: Mehrere Dateien in Warteschlange mit Fortschrittstracking pro Datei.
- Untertitelanalytik & deterministisches QA: gruppierte Inhalts-/Timing-/Qualitätsmetriken plus regelbasierte Validierung (`analyze`/`qa`, JSON/CSV).
- Übersetzungsbenchmarks: reproduzierbarer Anbietervergleich mit JSON/CSV-Berichten und Offline-Analyse-Notebook.
- Lokaler SQLite-Verlauf: Jede Ausführung mit aggregierten Metriken aufgezeichnet (Verlaufsseite, `history`-CLI); keine Texte, Schlüssel oder Medien gespeichert.
- Lokale REST-API (optionales `[api]`-Extra): `/api/v1` mit Analyse-, QA-, Übersetzungs-/Verarbeitungs-/Transkriptions-/Pipeline-Jobs, Verlauf, Benchmarks, OpenAPI-Docs; bindet standardmäßig an localhost, keine Authentifizierung.
- Lokale Cohere-Transkription: Audio/Video → Untertitel für Analytik, QA, Bereinigung, Übersetzung, Burn-in. Die CrispASR-Runtime und das Modell sind nicht gebündelt; sie laden einmal, fixiert per Version und SHA-256, beim ersten Gebrauch herunter.
- Ende-zu-Ende-Medienpipeline: `srt4u pipeline` / Pipeline-Seite / `POST /api/v1/pipeline` verkettet Transkription → Bereinigung → Analytik → QA → optionale Übersetzung → finales QA → Export → optionales Burn-in, mit Fehlern pro Stufe und kooperativer Abbrechung zwischen den Stufen.
- Headless-CLI: Batches verarbeiten, Untertitelmetriken analysieren und deterministisches QA mit JSON/CSV-Exporten ohne PyQt6-Start.
- Parallele Ausführung: Multithread-Blockübersetzung zur Beschleunigung großer Untertiteldateien.
- Dunkles / helles Design (Verdigris): sofortiger Wechsel zwischen dunklem und hellem Modus.

## Installation & Ausführung

### Anforderungen
- Python 3.14 oder höher
- [`uv`](https://docs.astral.sh/uv/); die einzige Python-Toolchain des Projekts

### Aus dem Quellcode ausführen

```bash
# Repository klonen
git clone https://github.com/marodriguezd/SRT4U-Subtitle-Processor.git
cd SRT4U-Subtitle-Processor

# Gesperrte Abhängigkeiten installieren (erstellt .venv aus uv.lock)
uv sync

# Desktop-Anwendung starten
uv run python main.py

# Ohne UI verarbeiten
uv run python -m application.cli process input.srt --output output.srt --clean
```

### Optionale Extras

```bash
uv sync --extra api            # lokale REST-API: srt4u serve (/api/v1, OpenAPI; standardmäßig localhost, keine Auth)
uv sync --extra dev            # pytest + ruff für Mitwirkende
```

> [!NOTE]
> Die Basisinstallation enthält den GUI- und CLI-Stack (PyQt6)
> sowie Analytik, QA, Übersetzung, Verlauf und die
> Pipeline für Untertitelinputs. Abhängigkeiten sind in
> `pyproject.toml` deklariert und mit Hashes in `uv.lock` fixiert; es gibt keine
> `requirements.txt` und keinen pip-Ablauf. Die Extras `[api]` und
> `[dev]` fügen FastAPI und Entwicklungswerkzeuge hinzu. Die Transkription braucht
> kein Extra: ihre CrispASR-Runtime ist eine heruntergeladene Begleit-Binary. Runtime
> und Modell sind nicht gebündelt; sie laden beim ersten Gebrauch mit vorheriger Ankündigung,
> fixiert per Version und SHA-256,
> herunter (`SRT4U_COHERE_DIR` verlagert den Cache). Burn-in erfordert FFmpeg; CI-
> Builds bündeln ein FFmpeg-Executable, während Source-Installationen ein nutzbares FFmpeg
> auf `PATH` oder im Anwendungsbundle benötigen.

### 60-Sekunden-Schnellstart

```bash
uv run python -m application.cli analyze input.srt --json
uv run python -m application.cli qa input.srt --strict
uv run python -m application.cli process input.srt --clean --translate --target en
uv run python -m application.cli transcribe clip.mp4 --model cohere-transcribe-2-nano --language auto
uv run python -m application.cli pipeline clip.mp4 --translate --target en -o out.srt --stats-json
uv run python -m application.cli serve  # Docs unter http://127.0.0.1:8000/docs
```

Architektur (GUI/CLI/API → Dienste → Anbieter/SQLite/FFmpeg) und Bereichs-
anleitungen: [docs/manual.md](docs/manual.md), [docs/cli.md](docs/cli.md), [docs/api.md](docs/api.md),
[docs/transcription.md](docs/transcription.md), [docs/pipeline.md](docs/pipeline.md),
[docs/database.md](docs/database.md).

### Vorgefertigte Binärdateien

Das aktuelle Release ist **[v1.2.0](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/tag/v1.2.0)**. GitHub Actions baut und hängt diese Assets für jeden `v*`-Tag an:

| Asset | Plattform | Architektur |
|---|---|---|
| [`SRT4U-Windows-x64.exe`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Windows-x64.exe) | Windows 10/11 | x86_64 |
| [`SRT4U-Windows-x64.msi`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Windows-x64.msi) | Windows 10/11 | x86_64 |
| [`SRT4U-Linux-x86_64.AppImage`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.AppImage) | Linux | x86_64 |
| [`SRT4U-Linux-x86_64.tar.gz`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.tar.gz) | Linux | x86_64 |
| [`SRT4U-Linux-x86_64.deb`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.deb) | Linux | x86_64 |
| [`SRT4U-Linux-x86_64.rpm`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.rpm) | Linux | x86_64 |
| [`SRT4U-macOS.dmg`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-macOS.dmg) | macOS (Apple Silicon) | **nur arm64**; startet nicht auf Intel-Macs |
| [`sbom.cdx.json`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/sbom.cdx.json) | CycloneDX-SBOM | — |
| [`checksums.txt`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/checksums.txt) | SHA-256-Prüfsummen der obigen Assets | — |

Die CI-Builds bündeln ein versionsgepinntes statisches FFmpeg-Executable, sodass Burn-in
out of the box funktioniert; Plattform-Laufzeitbibliotheksanforderungen gelten weiterhin.
Source-Installationen (voriger Abschnitt) benötigen ein nutzbares FFmpeg auf `PATH` für Burn-in.

## Headless-CLI

Die CLI nutzt `SubtitleService` wieder, um ohne Erzeugung einer Qt-Anwendung zu bereinigen, zu übersetzen, Formate zu konvertieren und Verzeichnisse in Batches zu verarbeiten. Nach `uv sync` `uv run srt4u process` ausführen; aus einem Checkout `uv run python -m application.cli process` nutzen. JSON-Presets und Optionen wie `--translate --source auto --target es --engine marian` werden unterstützt. Siehe [docs/cli.md](docs/cli.md) für Beispiele, Preset-Schlüssel und Ausgabeverhalten.

## Analytik & QA

`analyze` berechnet gruppierte Inhalts-, Timing-, Qualitäts- und Verarbeitungsmetriken. `qa` meldet deterministische Untertitelprobleme mit konfigurierbaren Schwellen. Beide Befehle unterstützen JSON; Analytik kann auch nach CSV exportiert werden. Siehe [docs/analytics.md](docs/analytics.md) für Metrikdefinitionen, Regeldefaults und CLI-Exportbeispiele.

## Übersetzungsanbieter & Metriken

`TranslationService` dispatched über `ProviderRegistry` an `MarianProvider`, den einzigen Übersetzungsanbieter: lokale opus-mt-Inferenz (der angeforderte Anbieter bleibt in den Metriken erhalten). Fehler sind normalisiert (`error_type`), Retries sind opt-in und Fallbacks explizit, konfigurierbar und zyklenfest. `translate_with_metrics()` gibt `TranslationResult` mit JSON-serialisierbarem `TranslationMetrics` zurück; die CLI druckt sie mit `--stats` oder `--stats-json`, und `estimated_cost` bleibt `null`; keine erfundenen Tarife.

`benchmark` fährt einen versionierten Datensatz gegen mehrere Anbieter über N Läufe und exportiert JSON/CSV für Offline-Analyse (`notebooks/benchmark_analysis.ipynb` + `analysis/benchmark_analysis.py`). Ausführungen werden in einem lokalen SQLite-Verlauf aufgezeichnet (`history`-CLI, Verlaufsseite, `--store` für Benchmarks): nur aggregierte Metriken; niemals Texte, Schlüssel oder Medien gespeichert.

Vertiefungen: [docs/providers.md](docs/providers.md), [docs/benchmarking.md](docs/benchmarking.md), [docs/benchmark_analysis.md](docs/benchmark_analysis.md), [docs/database.md](docs/database.md), [docs/api.md](docs/api.md), [docs/transcription.md](docs/transcription.md) und [docs/pipeline.md](docs/pipeline.md).

## Tests ausführen

Die Testsuite deckt Parsing, Bereinigung, formatübergreifende Konvertierung, freie Übersetzung, UI-Flows, UI-Layoutregression (Clipped-Text-Erkennung in 6 Sprachen × 2 Designs) und Dialoggeometrie-Invarianten ab:

```bash
uv run --extra dev pytest tests/ -m "not network"  # kein Netzwerk, Schlüssel oder Transkriptionsmodelle nötig
uv run --extra dev pytest tests/ -m "not network" --cov=application --cov-report=term-missing  # dieselbe Suite mit Coverage (Floor: 62%, siehe [tool.coverage.report])
```

Die Standard-Suite ist deterministisch: kein Netzwerk, keine API-Schlüssel, Transkriptionsmodelle oder Medien-Fixtures. Opt-in-Integrationssuiten (echtes Marian, echtes Cohere, E2E mit echten Medien) und ihre exakten Umgebungsvariablen sind in [docs/testing.md](docs/testing.md) dokumentiert.

## Entwicklerwerkzeuge

### Screenshot-Galerie-Generator

`tools/regenerate_screenshots.py` regeneriert die Offscreen-Visual-Verifikationsgalerie für UI-Review: die Hauptfensterseiten (Home, Einstellungen, Über) × den 6 UI-Sprachen × dunkle/helle Designs, plus Burn-in-Dialog, Fortschrittsmodals, thematisierter Dateidialog (dunkel/hell) und Meldungsbox pro Sprache.

```bash
QT_QPA_PLATFORM=offscreen uv run python tools/regenerate_screenshots.py [--out DIR] [--langs en,es,...]
```

- Ausgabe standardmäßig nach `/tmp/srt4u-shots` (64 PNGs mit den 6 UI-Sprachen); vorherige PNGs im Zielverzeichnis werden überschrieben.
- Die Qt-Offscreen-Plattform wird ohne Display genutzt, und der FFmpeg-Burn-in-Worker ist neutralisiert, sodass das Tool headless sicher läuft.
- Die resultierende Größe und deklarierte Mindestgröße jedes Dialogs werden als schneller Geometrie-Sanity-Check gedruckt (`size == min` erwartet).
- Das Tool ist via `tests/test_screenshot_tool.py`-Smoke-Test gegen Bit-Rot geschützt, der es in einem Subprozess bei jedem CI-Testjob ausführt.

## Logs & Fehlerbehebung

Fehler werden in eine rotierende Logdatei geschrieben (512 KB × 3), statt verschluckt zu werden:

| Plattform | Ort |
|---|---|
| Windows | `%APPDATA%\SRT4U\srt4u.log` |
| macOS | `~/Library/Application Support/SRT4U/srt4u.log` |
| Linux | `~/.config/SRT4U/srt4u.log` (oder `$XDG_CONFIG_HOME/SRT4U/srt4u.log`) |

Sie zeichnet Konfigurations-Lese-/Schreibfehler, Übersetzungsengine-Fehler pro Block, FFmpeg-Erkennungs-/Dauer-/Dimensionsprobleme, unerwartete Ausnahmen (mit Traceback) und den finalen Exit-Code auf. Qts eigene Meldungen werden dorthin geroutet (`qWarning`/`qCritical`/`qFatal`, und `qDebug`/`qInfo` auf Debug-Level), sodass Multimedia-/Codec-Warnungen und Plattform-Plugin-Diagnostik neben den app-eigenen Einträgen auftauchen. Wenn ein Fehler anwendersichtbar ist; Einstellungen nicht gespeichert, unvollständige Übersetzung, unlesbare Einstellungsdatei, unbehandelter Fehler; zeigt die App einen Dialog mit Verweis auf diese Datei.

## Unterstützte Formate

| Format | Erweiterung | Lesen | Schreiben | Stilerhalt |
|---|---|:---:|:---:|:---:|
| SubRip Subtitle | `.srt` | Ja | Ja | Ja (HTML-Tags) |
| Web Video Text Tracks | `.vtt` | Ja | Ja | Ja (Cue-Settings & Tags) |
| Advanced SubStation Alpha | `.ass` / `.ssa` | Ja | Ja | Ja (Stile & Positionen) |
| Klartext-Dialog | `.txt` | Ja | Ja | Nur Zeilen |

## Datenschutz

SRT4U läuft lokal: Übersetzung und Transkription laufen auf dem Gerät, und Untertiteltext verlässt den Rechner nie. Ihre Runtimes und Modelle werden beim ersten Einsatz heruntergeladen. Der Ausführungsverlauf in der lokalen SQLite-Datenbank hält nur aggregierte Metriken: keine Untertiteltexte, API-Schlüssel oder Medien. Die optionale REST-API bindet standardmäßig an localhost und hat keine Authentifizierung; betreibe sie daher nur auf Loopback oder in einem vertrauenswürdigen Netz.

## Lizenz

SRT4U ist freie Software unter der GNU General Public License v3.0 only. Der vollständige Text steht in [LICENSE](LICENSE).
