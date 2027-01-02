# Transcripción audiovisual local (Cohere)

SRT4U convierte audio/vídeo en subtítulos que entran directamente al flujo
existente: Analytics → QA → limpieza → traducción → exportación → burn-in.

## Arquitectura

```
TranscriptionProvider (ABC, application/services/transcription_providers.py)
        │ registry TranscriptionRegistry ("cohere")
        ▼
CohereProvider (transcription_cohere.py, binario compañero CrispASR)
        │ TranscriptionResult + TranscriptionMetrics (transcription_models.py)
        ▼
TranscriptionService (coordinador: valida medio, resuelve backend, renderiza)
        │ to_subtitle_items() → SubtitleItem existentes
        ▼
SubtitleService.format_output() → SRT/VTT/ASS → Analytics/QA/history
```

GUI, CLI y API comparten `TranscriptionService`; las rutas no contienen
lógica y el dominio nunca importa FastAPI ni PyQt. La interfaz es extensible:
otro motor se añade implementando `TranscriptionProvider` y registrándolo.

## Proveedor Cohere: CrispASR fijado y backend declarado

El único motor de transcripción es Cohere Transcribe 2.0 Nano, ejecutado por
el binario compañero CrispASR 0.8.61 (GGUF q8_0, Apache-2.0). Whisper salió
del producto en la pieza P1b: no queda ningún proveedor alternativo ni
ninguna dependencia Python de transcripción. Nada se empaqueta: el runtime y
el modelo se descargan en el primer uso, fijados por versión y SHA-256 por
plataforma (en Linux x86_64 con CUDA, también las ruedas CUDA 13 de PyPI que
traen `libcudart`/`libcublas`, porque la tarball de CrispASR no las
incluye). El modelo en caché solo se acepta si su SHA-256 coincide con el
fijado; el tamaño por sí solo no basta. Todo queda en la carpeta
`cohere` del directorio de
configuración (variables `SRT4U_COHERE_DIR`, `SRT4U_COHERE_BIN` y
`SRT4U_COHERE_MODEL` para reubicar o sustituir piezas).

La escalera de backend es CUDA (ancho por VRAM sondeada: una instancia por
cada ~1200 MiB, máximo 3) → Vulkan en GPU integrada → CPU. Ningún escalón es
silencioso: al primer uso, una sonda de arranque (1 s de silencio) obliga al
runtime a declarar su backend en su propio log; esa declaración — no la
esperada — es la que viaja en `TranscriptionResult.metadata`
(`backend`, `backend_expected`, `backend_mismatch`) y en
`TranscriptionMetrics.device`, visible en CLI, API y GUI. Si un fragmento
declara un backend distinto del de la sonda, la divergencia se anuncia como
evento de progreso en el momento en que ocurre y el titular pasa a ser el
backend en el que corrió el trabajo (`mixed` si los fragmentos se
reparten); la declaración de la sonda queda en `backend_probe`, y el
resultado de la API expone además `backend_mismatch` y
`backend_declarations`. Las cifras
definitivas de la escalera se fijan con la medición P0 en el portátil de
referencia; hasta entonces la regla de ancho es la medida en el estudio de
ASR de escritorio (ancho 3 con pico de 3,4 GB en una tarjeta de 4 GB).

Antes de transcribir, el pre-ASR prepara el audio (pieza P2). El audio
completo se extrae como WAV 16 kHz mono con el FFmpeg del producto y el
mapa de silencios de Silero se obtiene de una **invocación separada** del
mismo binario fijado con `--vad`: esa bandera nunca se combina con una
corrida de transcripción (con `cohere_v2` termina sin transcribir), pero
como etapa propia su log declara cada segmento de habla, y una salida que
no se puede verificar entera es un error, nunca un mapa vacío en silencio.
El modelo de Silero (v6.3.0) no lo descarga SRT4U: lo descarga el propio
binario fijado en su primer uso, desde una URL con el commit completo
(`baa429e…` de `cstr/silero-vad-GGUF`), así que su versión la determina el
pin del binario; SRT4U no lo hashea.
Sobre ese mapa, el enrutador agrupa el habla en **ventanas de hasta 35 s**
(el chunk interno del motor, donde un solo idioma está garantizado) con
todos los cortes en silencios — ya no hay cortes por reloj. Cada ventana
se transcribe una vez con `-ojf` (los segmentos nacen de los tiempos por
palabra, nunca del bloque único de la salida por defecto) y su idioma
detectado queda anotado en cada segmento resultante. Con `--language
auto`, el habla que el motor descarta dentro de una ventana comprometida
(un segmento de habla sin ninguna palabra encima) se **re-decodifica
sola**: así un inserto en otro idioma se recupera con su idioma en vez de
perderse, que es lo que el estudio de hot words midió que hace el motor
con los fragmentos mixtos. Las costuras nunca cruzan un cambio de idioma.
Si el idioma detectado **oscila** (4 o más cambios en un fichero), la app
avisa de que los insertos cortos en otro idioma pueden perderse y la
oscilación queda registrada en el resultado (`language_switches`,
`language_spans`, `language_oscillation_warning` en los metadatos; la API
expone cambios y aviso) — es la limitación declarada del code-switching.
Con un idioma fijado por el usuario no hay detección ni rescate: las
ventanas se decodifican con ese idioma y la anotación es la suya. Los 15
idiomas del modelo están soportados; cualquier otro se rechaza antes de
descargar nada.

El post-proceso (pieza P3, `transcription_post.py`) convierte el flujo
de palabras enrutado en los segmentos finales. Primero
**reconcilia** los puntos donde dos unidades se tocan — fronteras de
ventana y de idioma y los tramos de rescate — con la propiedad que el
estudio de formato largo fijó como defecto a retirar (la costura como
concentrador de error por duplicación): cada palabra hablada aparece
exactamente una vez y el orden temporal se conserva. Donde dos unidades
se solapan, la zona de solape es de la unidad posterior y las palabras
de la anterior centradas en ella se descartan, salvo que la posterior
no tenga palabras centradas en la zona (una copia vacía no borra nada);
y una palabra que repite a otra ya conservada de otra unidad — mismo
texto normalizado y solape temporal mayor que la mitad del tramo
corto — se descarta, quedándose la copia centrada dentro de su propio
tramo. Sobre el material grabado del estudio, esta regla mide densidad
de error en la costura ×1,00 (EN) / ×1,19 (ES) frente al ×3,6 / ×2,7
del cosido del estudio, con WER global mejor que el de ese cosido
(3,75 % frente a 4,82 %; 15,63 % frente a 17,78 %); el balance de
palabras en la zona queda en el suelo de una sola copia (−3,7 % EN,
+8,5 % ES: el flujo reconciliado deja en la zona 826/866 palabras,
frente a las 828/866 de la mejor copia por separado — la duplicación
desaparece y queda la desviación que una sola copia ya trae contra la
referencia automática; convención de conteo y cifras re-derivables con
el script `measure_zone_balance.py`, depositado junto al material del
estudio de formato largo: una palabra cuenta en la zona si su inicio
cae en el intervalo de solape, con la normalización del banco), y a
nivel de fichero completo en 0,984 / 1,017.
Después **formatea los dígitos** por palabra según el idioma de su
tramo, y solo donde la lectura es inequívoca: el separador decimal de
un decimal suelto (uno o dos dígitos de fracción) pasa al del idioma
(coma en es/de/fr/it, punto en en/zh) y el signo de porcentaje se
separa solo en español («100 %»). Los grupos de miles conservan el
formato del motor («2,500», «2.500») y el post nunca inventa un
separador ni un signo: las dos pérdidas medidas en el reconocimiento
(«dos coma cinco por ciento» → «2 5» y «veintinueve euros con noventa
y cinco céntimos» → «29 95 euros») quedan como limitación declarada
del motor, porque el formato no puede recuperar información que el
reconocimiento no emitió. Por último **segmenta** cada tramo de idioma
en cues: corte tras puntuación final de frase, corte ante una pausa
mayor de 700 ms, y techos de 7 s y 84 caracteres; cuando un techo
fuerza el corte, este cae en la última puntuación de cláusula (, ; :)
que deje una cabeza sustancial, en vez de partir a mitad de cláusula.
Ningún cue cruza un cambio de idioma. El contrato vive en
`tests/test_transcription_post.py`; la certificación de formato largo
de la cadena enrutada completa es opt-in en
`tests/test_transcription_cohere_real.py` (puertas de WER por vídeo
del estudio y balance global) y queda pendiente de la sesión del
portátil junto a la medición P0.

La certificación del proveedor en la suite usa un binario stub con salidas
`-ojf` reales grabadas en el estudio (`tests/test_transcription_cohere.py`)
y el contrato del enrutador — mapa de silencios, ventanas, rescate de los
clips mixtos del estudio y cero falsos partidos en material monolingüe —
se certifica en `tests/test_transcription_pre_asr.py`. La corrida real de
extremo a extremo es opt-in (`tests/test_transcription_cohere_real.py`,
ver `docs/testing.md`) y queda pendiente de la sesión de medición en el
portátil; allí el clip monolingüe debe además cerrar con
`language_switches == 0` y los mixtos con su número de cambios esperado.

## Palabras clave (hot words)

La pieza P5 añade el mecanismo dual que el estudio de hot words midió
como complementario: **sesgo de decodificación** y **capa correctora**,
con diccionarios separados por idioma (el motor no mezcla idiomas: el
inserto en el otro idioma se omite entero). El sesgo alimenta
`--hotwords` por idioma de decodificación: con idioma fijado, solo su
diccionario; en automático, la unión de los diccionarios activos — el
motor compromete un idioma por fragmento y la precisión por idioma
vive en la corrección. Solo sesgan nombres y términos: las reglas
ancladas de palabra común (`flour`, `cocer`/`coser`) nunca sesgan,
porque su precisión es el ancla y sesgar hacia ellas empujaría el
error simétrico. La lista va acotada a **100 términos** por
decodificación (techo interino) con prioridad determinista: primero
las entradas del dominio seleccionado, después la capa del usuario,
después la interna.

La corrección es el primer paso de transformación del post: corre
sobre el flujo **ya reconciliado** — el prototipo del estudio también
corregía el flujo ensamblado, y corregir por unidad podría
desincronizar la guarda de duplicados de la costura si una copia se
corrige y su gemela no —, por tramo de idioma enrutado y con la
semántica del prototipo (barrido de izquierda a derecha, primera
regla que casa en cada posición, `anchor_before` contra la salida ya
corregida). Cada disparo queda **registrado** en los metadatos del
resultado (`hotword_fires`: regla, capa, forma oída, forma correcta y
tiempos; más `hotword_fire_count`, `hotwords_bias_terms`,
`hotword_domains` y `hotwords_enabled`), y la API lo expone en el
resultado como expone el backend y los cambios de idioma.

Los diccionarios son **dos capas con precedencia** (decisión 8-A). El
**interno verificado** va empaquetado con la app — la semilla son las
reglas v2 del estudio —, no se edita desde la app y solo crece por la
puerta de admisión de `tests/test_transcription_hotwords.py`: batería
por entrada (dispara en su forma errónea con su ancla, nunca en su
forma correcta, nunca sin su ancla), controles del estudio a cero
falsos positivos y la puerta del estudio reproducida dentro del
producto (carriles calientes EN 12,458 % → 10,438 % y ES 17,836 % →
15,205 % de WER con los disparos registrados). La regla degradada por
la puerta C del estudio («an orlando») viaja acotada al dominio
`dark-souls`, su condición de admisión registrada: sin ese dominio
activo no puede disparar. La capa del **usuario** vive en
`hotwords_user.json` junto a `settings.json`, se edita en Ajustes
(por idioma y dominio opcional; sin forma oída, la entrada es un
término solo de sesgo) y manda sobre la interna en su capa, con los
disparos registrados igual. La capa está activa por defecto
(interruptor en Ajustes, `--no-hotwords` en el CLI) y los dominios se
activan por corrida (`--hotword-domain`, repetible, o el campo de
Ajustes). Hoy el diccionario interno cubre el par medido es/en; en
otros idiomas la capa es inerte.

La **medición de escala** (decisión 6-A) vive como puerta permanente
en dos mitades: el mecanismo — techo y prioridad de la lista de
sesgo — está certificado en la suite con el stub, y la medición con
binario real a 10/100/500 términos es opt-in en
`tests/test_transcription_cohere_real.py`
(`SRT4U_TEST_HOTWORDS_SCALE=1`, con la puerta de disparos
`SRT4U_TEST_HOTWORDS_GATE=1` para los clips del estudio), pendiente
de la sesión del portátil que fijará el techo definitivo; si a 500
degrada, el diccionario activo por fragmento se acotará por dominio
con esa medición como evidencia.

## Instalación

La transcripción no necesita ningún extra de Python: el motor es el binario
CrispASR que se descarga en el primer uso. La instalación base (GUI + CLI)
ya la incluye; en plataformas sin runtime CrispASR publicado, la página
avisa y desactiva el inicio, y la app sigue funcionando.

## Modelo

| Modelo | Tamaño aprox. | Uso |
|---|---|---|
| cohere-transcribe-2-nano | ~481 MB | modelo único del producto |

El modelo se descarga **una vez** desde Hugging Face a su caché; CLI, API y
GUI avisan antes (`Modelo cohere/cohere-transcribe-2-nano (481 MB, …): se
descarga una vez si no está en caché`). Si el modelo no está disponible →
`model_unavailable` controlado, sin trazas al usuario.

## Formatos de entrada

Vídeo: mp4, mkv, webm, mov, avi, m4v, mpg, mpeg. Audio: mp3, wav, m4a, ogg,
oga, opus, flac, aac, wma. Sin parser propio: el audio se extrae como WAV
16 kHz mono con el FFmpeg del producto. Si FFmpeg no puede leer el medio o
el archivo es ilegible → `ffmpeg_unavailable` / `invalid_file`.

## CLI

```bash
python -m application.cli transcribe video.mp4 \
    --model cohere-transcribe-2-nano --language auto --format srt -o subs.srt
python -m application.cli transcribe audio.mp3 --language es --format vtt
```

`--language auto` (defecto) detecta el idioma. `--device auto|cpu|cuda`.
`--stats-json` emite métricas; `--db/--no-history` controlan el historial.
`--no-hotwords` desactiva el sesgo y la corrección por palabras clave;
`--hotword-domain NOMBRE` (repetible) activa un diccionario de dominio.
Headless, mismos códigos que el resto del CLI (0 ok, 2 error).

## API

`POST /api/v1/transcribe` (multipart, tope 500 MB) → `202 {job_id}` y
`GET /api/v1/jobs/{id}` con el resultado (`output_content`, `language`,
`metrics`). Mismo `TranscriptionService` que CLI/GUI; el trabajo pesado
corre en `JobManager`, nunca en el request. Sin backend en la plataforma →
job `failed` con mensaje seguro (`provider_not_installed`).

```bash
curl -F file=@clip.mp4 -F model=cohere-transcribe-2-nano -F language=es \
  http://127.0.0.1:8000/api/v1/transcribe
```

## GUI

Página **Transcribir** (icono play): elegir archivo, modelo, idioma, formato,
dispositivo, iniciar con `ProgressModal`, cancelación cooperativa (el backend
revisa la cancelación entre fragmentos; sin porcentajes inventados: muestra
segmentos, % real si se conoce la duración, o tiempo transcurrido), guardado
`*_transcribed.srt` y reutilización de la página de resultado (abrir archivo/
carpeta). Sin backend en la plataforma: aviso + botón desactivado, la app
sigue funcionando.

## Segmentación y salida

Cada segmento validado → `SubtitleItem` (reindexado, `end > start`, vacíos
descartados). SRT/VTT/ASS reutilizan `SubtitleService.format_output()`; desde ahí
valen `analyze_subtitles`, `qa_subtitles`, limpieza, traducción y burn-in sin
cambios.

## Métricas (`TranscriptionMetrics`)

`provider, model, source_language (detectado), segment_count,
characters/words_output, media_duration_ms, processing_duration_ms,
real_time_factor (= processing/media, solo si ambos conocidos),
success, error_type, device`. JSON-serializables.

## Historial (`operation = transcription`)

Por ejecución: archivo, formato de salida, provider, modelo, idioma
detectado, nº cues, duración del medio (`media_duration_ms`, columna nueva
por migración v2), tiempo de proceso, éxito y tipo de error. **Nunca**: audio,
vídeo, textos del transcript, claves ni secretos.

## Errores normalizados

`provider_not_installed, model_unavailable, invalid_file,
ffmpeg_unavailable, unsupported_format, out_of_memory, cancelled, unknown`.
Mensajes cortos al usuario; detalle solo en log; sin stack traces en
CLI/API/GUI.
Cuando CrispASR sale con código ≠ 0, la excepción local incluye los
últimos 300 caracteres de su stderr como ayuda diagnóstica en la propia
máquina (CLI y log de la app): es un comportamiento elegido y acotado —
la API lo reduce con `safe_detail` a la categoría normalizada y la GUI y
el historial solo muestran el tipo de error o el mensaje genérico, así
que la cola nunca llega a esas superficies.

## Privacidad

Inferencia 100% local; el único tráfico es la descarga única del runtime y
del modelo, ambos fijados por SHA-256.
No se registra contenido, no se guarda multimedia, no se loguean textos.

## Rendimiento

Sin optimización prematura: se registran modelo, duración del medio, tiempo
de proceso, dispositivo y RTF por ejecución (historial + `--stats-json`).

## Limitaciones

Sin diarización, sin hablantes, sin streaming, sin traducción simultánea,
sin resumen/embeddings/RAG, sin nube. La
cancelación es cooperativa entre fragmentos (un fragmento en curso termina
antes de abortar). Los jobs en memoria se pierden al reiniciar.

## Packaging

- La app base (PyInstaller) ya incluye la transcripción: no hay extra de
  Python que añadir. El ejecutable FFmpeg del producto sí es necesario
  (extrae el audio y alimenta el burn-in).
- **No** empaquetar el runtime ni el modelo: se descargan una vez con aviso,
  fijados por versión y SHA-256 (runtime ~10–615 MB según plataforma y
  backend; modelo ~481 MB).

## Tests

```bash
python -m pytest -q tests/test_transcription.py -m "not network"  # fake
python -m pytest -q tests/test_transcription_cohere.py -m "not network"  # stub
SRT4U_TEST_REAL_COHERE=1 SRT4U_TEST_MEDIA=clip.mp4 \
  python -m pytest tests/test_transcription_cohere_real.py -q -s  # opcional
```

El test real exige medio local y descarga el runtime y el modelo reales;
nunca corre en la suite normal. Matriz completa de
integración (marker `network` y e2e con media real):
[testing.md](testing.md).
