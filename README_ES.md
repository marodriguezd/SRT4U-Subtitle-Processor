<div align="center">
  <img src="assets/icon.png" alt="logotipo de SRT4U" height="96" />
</div>

# SRT4U - Subtitle Processor

[![Licencia: GPL-3.0-only](https://img.shields.io/badge/Licencia-GPL--3.0--only-blue.svg)](LICENSE)
[![Python: 3.14+](https://img.shields.io/badge/Python-3.14+-3776AB.svg?logo=python&logoColor=white)](https://python.org)
[![PyQt6](https://img.shields.io/badge/GUI-PyQt6-41CD52.svg?logo=qt&logoColor=white)](https://pypi.org/project/PyQt6/)
[![Plataformas](https://img.shields.io/badge/Plataformas-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey.svg)]

[**English**](README.md) | **Español** | [**Deutsch**](README_DE.md) | [**Français**](README_FR.md) | [**Italiano**](README_IT.md) | [**中文**](README_ZH.md)

Aplicación de escritorio para traducir, editar, limpiar y convertir archivos de subtítulos (`.srt`, `.vtt`, `.ass`/`.ssa`, `.txt`) con reproductor de vídeo sincronizado en tiempo real e incrustación directa en vídeo (Burn-In / Hardsub).

Release actual: **[v1.2.0](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/tag/v1.2.0)** (Latest). Ver [RELEASE_NOTES.md](RELEASE_NOTES.md) para más detalles.

![Vista previa de SRT4U](assets/preview_es.png)

![Diálogo de burn-in](assets/burn_en_light.png)

![Página de Pipeline](assets/pipeline_en_light.png)

## Dos maneras de ejecutar SRT4U

SRT4U es una sola aplicación con dos maneras soportadas de
ejecutarla. Difieren en lo que instalas y en cómo se ejecuta el
núcleo de subtítulos (parseo, limpieza, QA, analítica) — nunca
en los resultados.

### Ruta A — Python puro

Clona el repositorio y ejecútalo todo a través de Python. No se
compila nada: `uv sync` y listo.

- **Qué obtienes:** la aplicación completa — GUI, CLI, API REST,
  traducción, transcripción, pipeline — con el núcleo de
  subtítulos calculado por la implementación en Python.
- **Qué necesitas:** Python 3.14+ y `uv`. Nada más.
- **Ten en cuenta:** FFmpeg solo hace falta para la incrustación
  en vídeo (y las utilidades de vídeo); todo lo demás funciona
  sin él. El extra opcional `api` solo se instala si necesitas
  la API REST; la transcripción no necesita ningún extra.
- **Ideal para:** probar SRT4U, contribuir, leer el código o
  aprender de él, y cualquier entorno donde compilar no sea una
  opción.

### Ruta B — Compilada (el «sándwich»)

La misma interfaz en Python, con el núcleo de subtítulos
ejecutado por un motor nativo compilado, por velocidad. La
puerta de admisión del motor es la paridad byte a byte con la
implementación en Python, y si el binario del motor no está, la
implementación en Python calcula el mismo resultado — el motor
es una optimización, nunca un requisito.

- **Linux y macOS:** el motor está escrito en
  [Blood](https://blood-lang.org) y se compila desde las
  fuentes de `engine/` con un solo comando (ver la receta). Hoy
  sirve los procesos sin traducción para archivos `.srt`,
  `.vtt`, `.ass` y `.txt`; los procesos con traducción siguen
  yendo por el camino de Python.
- **Windows:** el motor es un gemelo en Rust del motor Blood,
  sujeto al mismo contrato y a la misma puerta de paridad, y
  se compila desde las fuentes de `engine-rs/` con un solo
  comando (ver la receta). La compilación de Windows lo incluye
  dentro del ejecutable, así que el instalador `.msi` es el
  sándwich completo.
- **Qué necesitas:** todo lo de la Ruta A, más el toolchain del
  motor: Blood en Linux y macOS, Rust en Windows (versión
  fijada; un solo comando de instalación en la receta).
- **Ideal para:** archivos grandes y trabajo por lotes en Linux,
  macOS y Windows hoy.

### La receta de construcción

Una sola receta construye cualquiera de las dos rutas en
cualquier sistema operativo: **[BUILDING.md](BUILDING.md)** —
requisitos por ruta, los pasos numerados, cómo compilar el
motor y cómo verificar el resultado. La sección
[Instalación y uso](#instalación-y-uso) de más abajo recorre la
Ruta A en detalle.

## Funcionalidades principales

- Interfaz multi-idioma (i18n):
  - Detección automática del idioma del sistema operativo al iniciar mediante `QLocale`.
  - Cambio dinámico en tiempo real entre idiomas sin reiniciar la aplicación.
  - 6 idiomas soportados: Español (`es`), Inglés (`en`), Alemán (`de`), Italiano (`it`), Francés (`fr`) y Chino Simplificado (`zh-CN`).
  - Doble selector: acceso rápido en la barra superior y selector permanente en la página de Configuración.
- Incrustación en vídeo (Hardsub / Burn-In):
  - Quema los subtítulos de forma permanente dentro del archivo de vídeo (`.mp4`, `.mkv`, `.webm`, etc.).
  - Configuración visual personalizada: Tamaño tipográfico, color (Blanco, Amarillo, Cian) y caja de fondo (semitransparente, sólida o ninguna: solo el contorno del texto, sin caja).
  - Escalado adaptativo según resolución: Los subtítulos mantienen la proporción visual óptima en cualquier resolución (desde 480p hasta 4K y formatos verticales de Reels/TikTok).
  - Corrección automática de solapamientos: Sanitizador que evita que subtítulos con tiempos superpuestos choquen o se monten en pantalla.
  - Modal de progreso en vivo con velocidad de codificación (x), tiempo transcurrido y tiempo restante estimado (ETA).
- Estudio de traducción y edición interactiva:
  - Editor en tarjetas divididas para revisar y afinar las traducciones línea por línea en caliente.
  - Sincronización bidireccional con el reproductor de vídeo (al pulsar sobre un subtítulo salta directamente al segundo del vídeo).
  - Búsqueda y filtrado instantáneo de líneas.
- Motores de traducción:
  - Marian (local): modelos opus-mt con inferencia CTranslate2 en tu propio equipo; el modelo de cada par de idiomas se descarga en el primer uso. Sin cuentas, sin claves API, nada sale del equipo.
- Limpiador automático: Elimina enlaces de Telegram (`t.me`), URLs, marcas de agua de fansubs, publicidad y notas musicales (`♪`), respetando las etiquetas de formato (`<i>`, `<b>`, estilos ASS).
- Conversor entre formatos: Conversión bidireccional entre `.srt`, `.vtt`, `.ass` y texto plano `.txt`.
- Procesamiento por lote: Cola de archivos con seguimiento de estado individual por archivo.
- Analytics y QA determinista: métricas agrupadas de contenido/tiempos/calidad más validación por reglas (`analyze`/`qa`, JSON/CSV).
- Benchmarks de traducción: comparación reproducible de providers con informes JSON/CSV y notebook de análisis.
- Historial local SQLite: cada ejecución registrada con métricas agregadas; sin textos, claves ni multimedia.
- API REST local (extra `[api]`): `/api/v1` con analyze, QA, jobs de translate/process/transcribe/pipeline, historial, benchmarks y OpenAPI; escucha en localhost por defecto, sin autenticación.
- Transcripción local Cohere: audio/vídeo → subtítulos para analytics, QA, limpieza, traducción y burn-in. El runtime CrispASR y el modelo no se empaquetan: se descargan una vez, fijados por versión y SHA-256, al primer uso.
- Pipeline audiovisual: `srt4u pipeline` / página Pipeline / `POST /api/v1/pipeline` (transcripción → limpieza → analytics → QA → traducción opcional → QA final → exportación → burn-in opcional), con errores por etapa y cancelación cooperativa entre etapas.
- CLI headless: Limpieza, traducción y conversión por lotes; incluye análisis de métricas y QA determinista con exportación JSON/CSV, sin iniciar PyQt6.
- Ejecución multihilo: Traducción simultánea de bloques de subtítulos para acelerar el procesamiento.
- Tema oscuro / claro (Verdigris): alternancia instantánea entre modo oscuro y claro.

## Instalación y uso

### Requisitos
- Python 3.14 o superior
- [`uv`](https://docs.astral.sh/uv/): la única herramienta Python del proyecto

### Ejecutar desde código fuente

```bash
# Clonar el repositorio
git clone https://github.com/marodriguezd/SRT4U-Subtitle-Processor.git
cd SRT4U-Subtitle-Processor

# Instalar las dependencias bloqueadas (crea .venv desde uv.lock)
uv sync

# Iniciar la aplicación de escritorio
uv run python main.py

# Procesar sin abrir la interfaz
uv run python -m application.cli process input.srt --output output.srt --clean
```

### Extras opcionales

```bash
uv sync --extra api            # API REST local: srt4u serve (/api/v1, OpenAPI; localhost por defecto, sin auth)
uv sync --extra dev            # pytest + ruff para contribuir
```

> [!NOTE]
> La instalación base incluye la GUI y la CLI (PyQt6),
> además de analytics, QA, traducción, historial y pipeline
> para archivos de subtítulos. Las dependencias se declaran en
> `pyproject.toml` y se fijan, con hashes, en `uv.lock`; no hay
> `requirements.txt` ni flujo pip. Los extras `[api]` y `[dev]`
> añaden FastAPI y herramientas de desarrollo. La transcripción no necesita
> extra: su runtime CrispASR es un binario compañero que se descarga. El runtime
> y el modelo no se empaquetan: se descargan al primer uso con aviso previo,
> fijados por versión y SHA-256
> (`SRT4U_COHERE_DIR` permite reubicar la caché). Burn-in necesita FFmpeg;
> las compilaciones de CI incluyen un ejecutable, mientras que una instalación
> desde código fuente requiere FFmpeg disponible en `PATH` o en el paquete.

### Quickstart en 60 segundos

```bash
uv run python -m application.cli analyze input.srt --json
uv run python -m application.cli qa input.srt --strict
uv run python -m application.cli process input.srt --clean --translate --target en
uv run python -m application.cli transcribe clip.mp4 --model cohere-transcribe-2-nano --language auto
uv run python -m application.cli pipeline clip.mp4 --translate --target en -o out.srt --stats-json
uv run python -m application.cli serve  # docs en http://127.0.0.1:8000/docs
```

Arquitectura (GUI/CLI/API → servicios → providers/SQLite/FFmpeg) y guías:
[docs/manual.md](docs/manual.md), [docs/cli.md](docs/cli.md), [docs/api.md](docs/api.md),
[docs/transcription.md](docs/transcription.md), [docs/pipeline.md](docs/pipeline.md),
[docs/database.md](docs/database.md).

### Binarios precompilados

La release actual es **[v1.2.0](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/tag/v1.2.0)**. GitHub Actions genera y adjunta estos assets para cada tag `v*`:

| Asset | Plataforma | Arquitectura |
|---|---|---|
| [`SRT4U-Windows-x64.exe`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Windows-x64.exe) | Windows 10/11 | x86_64 |
| [`SRT4U-Windows-x64.msi`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Windows-x64.msi) | Windows 10/11 | x86_64 |
| [`SRT4U-Linux-x86_64.AppImage`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.AppImage) | Linux | x86_64 |
| [`SRT4U-Linux-x86_64.tar.gz`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.tar.gz) | Linux | x86_64 |
| [`SRT4U-Linux-x86_64.deb`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.deb) | Linux | x86_64 |
| [`SRT4U-Linux-x86_64.rpm`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.rpm) | Linux | x86_64 |
| [`SRT4U-macOS.dmg`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-macOS.dmg) | macOS (Apple Silicon) | **solo arm64**; no arranca en Macs Intel |
| [`sbom.cdx.json`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/sbom.cdx.json) | SBOM CycloneDX | — |
| [`checksums.txt`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/checksums.txt) | Sumas SHA-256 de los assets anteriores | — |

Las compilaciones de CI incluyen un ejecutable de FFmpeg estático fijado por
versión, así que el burn-in funciona sin pasos extra; los requisitos de
bibliotecas del sistema siguen aplicando. Una instalación desde código fuente
(sección anterior) necesita FFmpeg disponible en `PATH` para el burn-in.

## CLI headless

La CLI reutiliza `SubtitleService` y permite limpiar, traducir, convertir formatos y procesar directorios por lotes sin crear una aplicación Qt. Tras `uv sync`, usa `uv run srt4u process`; desde el repositorio puedes ejecutar `uv run python -m application.cli process`. También admite presets JSON y opciones como `--translate --source auto --target es --engine marian`. Consulta [docs/cli.md](docs/cli.md) para ejemplos, claves del preset y detalles de salida.

## Analytics y QA

`analyze` calcula métricas agrupadas de contenido, tiempos, calidad y procesamiento. `qa` detecta problemas deterministas con límites configurables. Ambos comandos admiten JSON; analytics también se puede exportar a CSV. Detalles, reglas y ejemplos de exportación en [docs/analytics.md](docs/analytics.md).

## Proveedores de traducción y métricas

`TranslationService` delega mediante `ProviderRegistry` en `MarianProvider`, el único proveedor de traducción: inferencia local opus-mt (el nombre solicitado se conserva en las métricas). Los errores están normalizados (`error_type`), los reintentos son opt-in y los fallbacks son explícitos, configurables y sin ciclos. `translate_with_metrics()` devuelve `TranslationResult` con `TranslationMetrics` serializable a JSON; la CLI los muestra con `--stats` o `--stats-json`, y `estimated_cost` se mantiene en `null`; sin tarifas inventadas.

`benchmark` ejecuta un dataset versionado contra varios providers durante N repeticiones y exporta JSON/CSV para análisis offline (`notebooks/benchmark_analysis.ipynb` + `analysis/benchmark_analysis.py`). Las ejecuciones se registran en un historial local SQLite (CLI `history`, página History, `--store` para benchmarks): solo métricas agregadas; nunca textos, claves ni multimedia.

Guías detalladas: [docs/providers.md](docs/providers.md), [docs/benchmarking.md](docs/benchmarking.md), [docs/benchmark_analysis.md](docs/benchmark_analysis.md), [docs/database.md](docs/database.md), [docs/api.md](docs/api.md), [docs/transcription.md](docs/transcription.md) y [docs/pipeline.md](docs/pipeline.md).

## Pruebas automatizadas

La flota de tests evalúa parseo, limpieza, conversiones entre formatos, traducción gratuita, flujos de interfaz, regresión de layout (detección de texto recortado en 6 idiomas × 2 temas) e invariantes de geometría de diálogos:

```bash
uv run --extra dev pytest tests/ -m "not network"  # sin red, claves ni modelos de transcripción
uv run --extra dev pytest tests/ -m "not network" --cov=application --cov-report=term-missing  # misma suite con cobertura (mínimo: 62 %, ver [tool.coverage.report])
```

La suite por defecto es determinista: sin red, claves de API, modelos de transcripción ni material multimedia. Las suites de integración opt-in (Marian real, Cohere real, e2e con media real) y sus variables de entorno están documentadas en [docs/testing.md](docs/testing.md).

## Herramientas de desarrollo

### Generador de galería de capturas

`tools/regenerate_screenshots.py` regenera la galería de verificación visual offscreen utilizada en la revisión de UI: páginas de la ventana principal (Inicio, Ajustes, Acerca de) × los 6 idiomas de UI × temas oscuro/claro, más el diálogo de burn-in, los modales de progreso, el diálogo de archivos tematizado (oscuro/claro) y un message box por idioma.

```bash
QT_QPA_PLATFORM=offscreen uv run python tools/regenerate_screenshots.py [--out DIR] [--langs en,es,...]
```

- La salida va por defecto a `/tmp/srt4u-shots` (64 PNG con los 6 idiomas de UI); los PNG previos del directorio se sobrescriben.
- Usa la plataforma offscreen de Qt si no hay display disponible y neutraliza el worker de FFmpeg, por lo que puede ejecutarse headless sin riesgo.
- Imprime el tamaño resultante y el mínimo declarado de cada diálogo como comprobación rápida de geometría (se espera `size == min`).
- La utilidad está protegida contra degradación por el test de humo `tests/test_screenshot_tool.py`, que la ejecuta en un subproceso en cada job de tests de CI.

## Logs y solución de problemas

Los fallos se escriben en un archivo de log rotativo (512 KB × 3) en lugar de silenciarse:

| Plataforma | Ubicación |
|---|---|
| Windows | `%APPDATA%\SRT4U\srt4u.log` |
| macOS | `~/Library/Application Support/SRT4U/srt4u.log` |
| Linux | `~/.config/SRT4U/srt4u.log` (o `$XDG_CONFIG_HOME/SRT4U/srt4u.log`) |

Los mensajes propios de Qt también se enrutan ahí (`qWarning`/`qCritical`/`qFatal`, y `qDebug`/`qInfo` a nivel debug), de modo que los avisos de multimedia/códecs y los diagnósticos de los plugins de plataforma aparecen junto a las entradas de la app. Registra fallos de lectura/escritura de la configuración, errores del motor de traducción por bloque, problemas de detección de FFmpeg (duración/dimensiones), excepciones inesperadas (con traza) y el código de salida final. Cuando el fallo afecta al usuario; ajustes no guardados, traducción incompleta, configuración ilegible, error inesperado; la app muestra un diálogo indicando ese archivo.

## Formatos soportados

| Formato | Extensión | Lectura | Escritura | Conserva estilos |
|---|---|:---:|:---:|:---:|
| SubRip Subtitle | `.srt` | Sí | Sí | Sí (etiquetas HTML) |
| Web Video Text Tracks | `.vtt` | Sí | Sí | Sí (parámetros de cue y tags) |
| Advanced SubStation Alpha | `.ass` / `.ssa` | Sí | Sí | Sí (estilos y posiciones) |
| Texto plano (diálogo) | `.txt` | Sí | Sí | Solo líneas |

## Privacidad

SRT4U se ejecuta en local: la traducción y la transcripción corren en el dispositivo, y el texto de los subtítulos nunca sale del equipo. Sus runtimes y modelos se descargan en el primer uso. El historial de ejecuciones de la base de datos SQLite local guarda solo métricas agregadas: ni textos de subtítulos, ni claves API, ni archivos multimedia. La API REST opcional escucha en localhost por defecto y no tiene autenticación, así que mantenla en loopback o en una red de confianza.

## Licencia

SRT4U es software libre bajo la Licencia Pública General GNU v3.0 únicamente. El texto completo está en [LICENSE](LICENSE).
