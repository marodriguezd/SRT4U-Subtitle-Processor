<div align="center">
  <img src="assets/icon.png" alt="logo SRT4U" height="96" />
</div>

# SRT4U - Subtitle Processor

[![License: GPL-3.0-only](https://img.shields.io/badge/License-GPL--3.0--only-blue.svg)](LICENSE)
[![Python: 3.14+](https://img.shields.io/badge/Python-3.14+-3776AB.svg?logo=python&logoColor=white)](https://python.org)
[![PyQt6](https://img.shields.io/badge/GUI-PyQt6-41CD52.svg?logo=qt&logoColor=white)](https://pypi.org/project/PyQt6/)
[![Platforms](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey.svg)]

[**English**](README.md) | [**Español**](README_ES.md) | [**Deutsch**](README_DE.md) | [**Français**](README_FR.md) | **Italiano** | [**中文**](README_ZH.md)

App desktop per tradurre, modificare, pulire e convertire file di sottotitoli (`.srt`, `.vtt`, `.ass`/`.ssa`, `.txt`) con un video player sincronizzato in tempo reale ed export diretto di burn-in video.

Release corrente: **[v1.2.0](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/tag/v1.2.0)** (Latest). Vedi [RELEASE_NOTES.md](RELEASE_NOTES.md) per i dettagli.

![Anteprima SRT4U](assets/preview_en.png)

![Finestra di burn-in](assets/burn_en_light.png)

![Pagina Pipeline](assets/pipeline_en_light.png)

## Due modi per eseguire SRT4U

SRT4U è un'unica applicazione con due modi supportati per
eseguirla. Differiscono per ciò che installi e per come viene
eseguito il nucleo dei sottotitoli (parsing, pulizia, QA,
analitica) — mai per i risultati.

### Percorso A — Python puro

Clona il repository ed esegui tutto tramite Python. Non si
compila nulla: `uv sync` e hai finito.

- **Cosa ottieni:** l'applicazione completa — GUI, CLI, API
  REST, traduzione, trascrizione, pipeline — con il nucleo dei
  sottotitoli calcolato dall'implementazione Python.
- **Cosa ti serve:** Python 3.14+ e `uv`. Nient'altro.
- **Da sapere:** FFmpeg serve solo per il burn-in video (e le
  utilità video); tutto il resto funziona anche senza. L'extra
  opzionale `api` si installa solo se ti serve l'API REST; la
  trascrizione non richiede alcun extra.
- **Ideale per:** provare SRT4U, contribuire, leggere il
  codice o imparare da esso, e qualsiasi ambiente in cui
  compilare non sia un'opzione.

### Percorso B — Compilato (il «sandwich»)

La stessa interfaccia Python, con il nucleo dei sottotitoli
eseguito da un motore nativo compilato, per la velocità. La
condizione di ammissione del motore è la parità byte per byte
con l'implementazione Python, e se il binario del motore
manca, l'implementazione Python calcola lo stesso risultato —
il motore è un'ottimizzazione, mai un requisito.

- **Linux e macOS:** il motore è scritto in
  [Blood](https://blood-lang.org) e si compila dai sorgenti in
  `engine/` con un solo comando (vedi la ricetta). Oggi serve
  le elaborazioni senza traduzione per i file `.srt`, `.vtt`,
  `.ass` e `.txt`; le elaborazioni con traduzione passano
  ancora dal percorso Python.
- **Windows:** il motore è un gemello in Rust del motore
  Blood, vincolato allo stesso contratto e alla stessa soglia
  di parità, e si compila dai sorgenti in `engine-rs/` con un
  solo comando (vedi la ricetta). La compilazione Windows lo
  include dentro l'eseguibile, così l'installer `.msi` è il
  sandwich completo.
- **Cosa ti serve:** tutto ciò che serve al Percorso A, più la
  toolchain del motore: Blood su Linux e macOS, Rust su Windows
  (versione fissata; un solo comando di installazione nella
  ricetta).
- **Ideale per:** file grandi ed elaborazioni in batch su Linux,
  macOS e Windows, già oggi.

### La ricetta di compilazione

Una sola ricetta compila entrambi i percorsi su qualsiasi
sistema operativo: **[BUILDING.md](BUILDING.md)** — requisiti
per percorso, i passi numerati, come compilare il motore e
come verificare il risultato. La sezione
[Installazione & Esecuzione](#installazione--esecuzione) più
sotto descrive il Percorso A in dettaglio.

## Funzionalità

- Interfaccia multilingua (i18n):
  - Rilevamento automatico della lingua di sistema all'avvio via `QLocale`.
  - Cambio lingua live senza riavviare l'app.
  - 6 lingue supportate: inglese (`en`), spagnolo (`es`), tedesco (`de`), italiano (`it`), francese (`fr`) e cinese semplificato (`zh-CN`).
  - Doppio accesso: selettore rapido nella barra superiore e selezione persistente nelle Impostazioni.
- Burn-In video (export hardsub):
  - Incorpora permanentemente i sottotitoli nei file video (`.mp4`, `.mkv`, `.webm`, ecc.).
  - Personalizzazione visiva: dimensione font, colore (bianco, giallo, ciano) e box di lettura (semitrasparenti, pieni o nessuno — solo il contorno del testo, senza box).
  - Rendering a risoluzione adattiva: i sottotitoli scalano proporzionalmente all'altezza video (da 480p a 4K e Reels/TikTok verticali).
  - Sanitizer anti-sovrapposizione automatico: impedisce ai timecode sovrapposti di collidere sullo schermo.
  - Modale di avanzamento in tempo reale con velocità di codifica (x), tempo trascorso ed ETA.
- Studio di traduzione interattivo:
  - Editor live di card fianco a fianco per rivedere e rifinire le traduzioni riga per riga.
  - Sincronizzato col video player integrato (clicca un sottotitolo per andare a quel frame video).
  - Ricerca e filtro istantanei dei cue.
- Motori di traduzione:
  - Marian (locale): modelli opus-mt con inferenza CTranslate2 sul tuo computer; il modello per ogni coppia di lingue si scarica al primo uso. Nessun account, nessuna chiave API, nulla lascia la macchina.
- Pulitore automatizzato: rimuove canali Telegram (`t.me`), URL, crediti fansub, annunci e marcatori musicali (`♪`) preservando dialoghi validi e tag di formattazione (`<i>`, `<b>`, stili ASS).
- Convertitore di formati: conversione bidirezionale tra `.srt`, `.vtt`, `.ass` e testo puro `.txt`.
- Elaborazione batch: coda multifile con tracciamento avanzamento per file.
- Analitica sottotitoli & QA deterministico: metriche raggruppate contenuto/timing/qualità più validazione a regole (`analyze`/`qa`, JSON/CSV).
- Benchmark di traduzione: confronto riproducibile tra provider con report JSON/CSV e notebook di analisi offline.
- Cronologia SQLite locale: ogni esecuzione registrata con metriche aggregate (pagina Cronologia, CLI `history`); mai testi, chiavi o media archiviati.
- API REST locale (extra opzionale `[api]`): `/api/v1` con job di analisi, QA, traduzione/elaborazione/trascrizione/pipeline, cronologia, benchmark, docs OpenAPI; bind su localhost di default, nessuna autenticazione.
- Trascrizione Cohere locale: audio/video → sottotitoli che alimentano analitica, QA, pulizia, traduzione, burn-in. Il runtime CrispASR e il modello non sono inclusi; si scaricano una volta, fissati per versione e SHA-256, al primo uso.
- Pipeline media end-to-end: `srt4u pipeline` / pagina Pipeline / `POST /api/v1/pipeline` che concatena trascrizione → pulizia → analitica → QA → traduzione opzionale → QA finale → export → burn-in opzionale, con errori per fase e cancellazione cooperativa tra le fasi.
- CLI headless: elabora batch, analizza metriche dei sottotitoli ed esegue QA deterministico con export JSON/CSV senza avviare PyQt6.
- Esecuzione parallela: traduzione a blocchi multithread per velocizzare file di sottotitoli grandi.
- Tema scuro / chiaro (Verdigris): cambio istantaneo tra modalità scura e chiara.

## Installazione & Esecuzione

### Requisiti
- Python 3.14 o superiore
- [`uv`](https://docs.astral.sh/uv/): l'unico strumento Python del progetto

### Esecuzione dai sorgenti

```bash
# Clonare il repository
git clone https://github.com/marodriguezd/SRT4U-Subtitle-Processor.git
cd SRT4U-Subtitle-Processor

# Installare le dipendenze bloccate (crea .venv da uv.lock)
uv sync

# Avviare l'applicazione desktop
uv run python main.py

# Elaborare senza aprire la UI
uv run python -m application.cli process input.srt --output output.srt --clean
```

### Extra opzionali

```bash
uv sync --extra api            # API REST locale: srt4u serve (/api/v1, OpenAPI; localhost di default, nessuna auth)
uv sync --extra dev            # pytest + ruff per contributori
```

> [!NOTE]
> L'installazione base include lo stack GUI e CLI (PyQt6)
> oltre ad analitica, QA, traduzione, cronologia e
> pipeline per input di sottotitoli. Le dipendenze sono dichiarate in
> `pyproject.toml` e fissate, con hash, in `uv.lock`; non esiste
> `requirements.txt` né un flusso pip. Gli extra `[api]` e
> `[dev]` aggiungono FastAPI e strumenti di sviluppo. La trascrizione non richiede
> extra: il suo runtime CrispASR è un binario compagno scaricato. Il runtime
> e il modello non sono inclusi; si scaricano al primo uso con preavviso,
> fissati per versione e SHA-256
> (`SRT4U_COHERE_DIR` sposta la cache). Il burn-in richiede FFmpeg; le build
> CI includono un eseguibile FFmpeg, mentre le installazioni da sorgenti necessitano di un FFmpeg
> usabile su `PATH` o nel bundle applicativo.

### Avvio in 60 secondi

```bash
uv run python -m application.cli analyze input.srt --json
uv run python -m application.cli qa input.srt --strict
uv run python -m application.cli process input.srt --clean --translate --target en
uv run python -m application.cli transcribe clip.mp4 --model cohere-transcribe-2-nano --language auto
uv run python -m application.cli pipeline clip.mp4 --translate --target en -o out.srt --stats-json
uv run python -m application.cli serve  # docs su http://127.0.0.1:8000/docs
```

Architettura (GUI/CLI/API → servizi → provider/SQLite/FFmpeg) e guide
per area: [docs/manual.md](docs/manual.md), [docs/cli.md](docs/cli.md), [docs/api.md](docs/api.md),
[docs/transcription.md](docs/transcription.md), [docs/pipeline.md](docs/pipeline.md),
[docs/database.md](docs/database.md).

### Binari precompilati

La release corrente è **[v1.2.0](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/tag/v1.2.0)**. GitHub Actions compila e allega questi asset per ogni tag `v*`:

| Asset | Piattaforma | Architettura |
|---|---|---|
| [`SRT4U-Windows-x64.exe`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Windows-x64.exe) | Windows 10/11 | x86_64 |
| [`SRT4U-Windows-x64.msi`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Windows-x64.msi) | Windows 10/11 | x86_64 |
| [`SRT4U-Linux-x86_64.AppImage`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.AppImage) | Linux | x86_64 |
| [`SRT4U-Linux-x86_64.tar.gz`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.tar.gz) | Linux | x86_64 |
| [`SRT4U-Linux-x86_64.deb`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.deb) | Linux | x86_64 |
| [`SRT4U-Linux-x86_64.rpm`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.rpm) | Linux | x86_64 |
| [`SRT4U-macOS.dmg`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-macOS.dmg) | macOS (Apple Silicon) | **solo arm64**; non si avvia su Mac Intel |
| [`sbom.cdx.json`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/sbom.cdx.json) | SBOM CycloneDX | — |
| [`checksums.txt`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/checksums.txt) | Checksum SHA-256 degli asset sopra | — |

Le build CI includono un eseguibile FFmpeg statico pinnato in versione, quindi il burn-in
funziona out of the box; restano validi i requisiti di librerie runtime della piattaforma.
Le installazioni da sorgenti (sezione precedente) necessitano di un FFmpeg usabile su `PATH`
per il burn-in.

## CLI headless

La CLI riusa `SubtitleService` per pulire, tradurre, convertire formati ed elaborare directory in batch senza creare un'applicazione Qt. Dopo `uv sync`, esegui `uv run srt4u process`; da un checkout usa `uv run python -m application.cli process`. Preset JSON e opzioni come `--translate --source auto --target es --engine marian` sono supportati. Vedi [docs/cli.md](docs/cli.md) per esempi, chiavi dei preset e comportamento di output.

## Analitica & QA

`analyze` calcola metriche raggruppate di contenuto, timing, qualità ed elaborazione. `qa` riporta problemi deterministici dei sottotitoli con soglie configurabili. Entrambi i comandi supportano JSON; l'analitica può anche essere esportata in CSV. Vedi [docs/analytics.md](docs/analytics.md) per definizioni delle metriche, default delle regole ed esempi di export CLI.

## Provider di traduzione & metriche

`TranslationService` smista tramite `ProviderRegistry` a `MarianProvider`, l'unico provider di traduzione: inferenza opus-mt locale (il provider richiesto è preservato nelle metriche). Gli errori sono normalizzati (`error_type`), i retry sono opt-in e i fallback espliciti, configurabili e senza cicli. `translate_with_metrics()` restituisce `TranslationResult` con `TranslationMetrics` serializzabile in JSON; la CLI li stampa con `--stats` o `--stats-json`, ed `estimated_cost` resta `null`; nessuna tariffa inventata.

`benchmark` esegue un dataset versionato contro diversi provider su N run ed esporta JSON/CSV per analisi offline (`notebooks/benchmark_analysis.ipynb` + `analysis/benchmark_analysis.py`). Le esecuzioni sono registrate in una cronologia SQLite locale (CLI `history`, pagina Cronologia, `--store` per i benchmark): solo metriche aggregate; mai testi, chiavi o media archiviati.

Approfondimenti: [docs/providers.md](docs/providers.md), [docs/benchmarking.md](docs/benchmarking.md), [docs/benchmark_analysis.md](docs/benchmark_analysis.md), [docs/database.md](docs/database.md), [docs/api.md](docs/api.md), [docs/transcription.md](docs/transcription.md) e [docs/pipeline.md](docs/pipeline.md).

## Esecuzione dei test

La suite di test copre parsing, pulizia, conversione tra formati, traduzione libera, flussi UI, regressione layout UI (rilevamento testo troncato in 6 lingue × 2 temi) e invarianti di geometria dei dialoghi:

```bash
uv run --extra dev pytest tests/ -m "not network"  # nessuna rete, chiavi o modelli di trascrizione necessari
uv run --extra dev pytest tests/ -m "not network" --cov=application --cov-report=term-missing  # stessa suite con copertura (floor: 62%, vedi [tool.coverage.report])
```

La suite predefinita è deterministica: nessuna rete, chiavi API, modelli di trascrizione o media. Le suite di integrazione opt-in (Marian reale, Cohere reale, e2e con media reali) e le loro variabili d'ambiente esatte sono documentate in [docs/testing.md](docs/testing.md).

## Strumenti sviluppatore

### Generatore galleria screenshot

`tools/regenerate_screenshots.py` rigenera la galleria di verifica visiva offscreen usata durante la review UI: le pagine della finestra principale (Home, Impostazioni, Info) × le 6 lingue UI × temi scuro/chiaro, più il dialogo di burn-in, i modali di avanzamento, il dialogo file temizzato (scuro/chiaro) e il message box per lingua.

```bash
QT_QPA_PLATFORM=offscreen uv run python tools/regenerate_screenshots.py [--out DIR] [--langs en,es,...]
```

- Output di default in `/tmp/srt4u-shots` (64 PNG con le 6 lingue UI); i PNG precedenti nella directory target sono sovrascritti.
- La piattaforma offscreen Qt è usata senza display, e il worker FFmpeg di burn-in è neutralizzato, quindi lo strumento gira headless in sicurezza.
- La dimensione risultante e minima dichiarata di ogni dialogo sono stampate come rapido sanity check di geometria (`size == min` atteso).
- Lo strumento è protetto dal bit-rot dallo smoke test `tests/test_screenshot_tool.py`, che lo esegue in un sottoprocesso a ogni job di test CI.

## Log & Risoluzione problemi

I fallimenti sono scritti in un file di log rotante (512 KB × 3) invece di essere inghiottiti:

| Piattaforma | Posizione |
|---|---|
| Windows | `%APPDATA%\SRT4U\srt4u.log` |
| macOS | `~/Library/Application Support/SRT4U/srt4u.log` |
| Linux | `~/.config/SRT4U/srt4u.log` (o `$XDG_CONFIG_HOME/SRT4U/srt4u.log`) |

Registra fallimenti di lettura/scrittura configurazione, errori del motore di traduzione per blocco, problemi di rilevamento/durata/dimensioni FFmpeg, eccezioni inattese (con traceback) e l'exit code finale. Anche i messaggi propri di Qt vi sono instradati (`qWarning`/`qCritical`/`qFatal`, e `qDebug`/`qInfo` a livello debug), così avvisi multimedia/codec e diagnostica dei plugin di piattaforma appaiono accanto alle voci proprie dell'app. Quando un fallimento è visibile all'utente; impostazioni non salvate, traduzione incompleta, file impostazioni illeggibile, errore non gestito; l'app mostra un dialogo che punta a questo file.

## Formati supportati

| Formato | Estensione | Lettura | Scrittura | Preservazione stile |
|---|---|:---:|:---:|:---:|
| SubRip Subtitle | `.srt` | Sì | Sì | Sì (tag HTML) |
| Web Video Text Tracks | `.vtt` | Sì | Sì | Sì (cue settings & tag) |
| Advanced SubStation Alpha | `.ass` / `.ssa` | Sì | Sì | Sì (stili & posizioni) |
| Dialogo testo puro | `.txt` | Sì | Sì | Solo righe |

## Privacy

SRT4U gira in locale: traduzione e trascrizione girano sul dispositivo, e il testo dei sottotitoli non lascia mai la macchina. I loro runtime e modelli si scaricano al primo uso. La cronologia di esecuzione nel database SQLite locale conserva solo metriche aggregate: nessun testo dei sottotitoli, chiave API o file multimediale. L'API REST opzionale si lega a localhost per impostazione predefinita e non ha autenticazione: tienila su loopback o su una rete fidata.

## Licenza

SRT4U è software libero sotto la GNU General Public License v3.0 only. Il testo completo è in [LICENSE](LICENSE).
