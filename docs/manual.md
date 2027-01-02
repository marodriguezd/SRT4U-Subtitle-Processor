# Manual de usuario — SRT4U

SRT4U es la navaja suiza local del subtitulado: entra cualquier
subtítulo o vídeo y sale limpio, corregido, traducido, transcrito,
convertido o quemado. Todo corre en tu máquina: la transcripción y
la traducción son locales, sin cuentas ni servicios externos.

Este manual se lee en **dos rutas**, como la propia app:

- **La ruta rápida**: lo que la app hace sola, con sus valores por
  defecto. Es la forma de trabajar sin comerse la cabeza.
- **La ruta de detalle**: cada ajuste, cada capa opcional y cada
  superficie completa (GUI, CLI y API), para quien quiera tocar.

Lee la ruta rápida y ponte a trabajar; baja a la de detalle solo
cuando quieras cambiar algo.

---

## Ruta rápida

### Las tres puertas de entrada

1. **Vídeo con subtítulos incrustados** → extráelos (página
   Convertir, tarjeta de extracción, o `srt4u extract`).
2. **Fichero de subtítulos suelto** (`.srt`, `.vtt`, `.ass`/`.ssa`,
   `.txt`) → ábrelo y procésalo directamente.
3. **Vídeo o audio sin subtítulos** → transcríbelo (página
   Transcribir o `srt4u transcribe`): la app crea los subtítulos
   desde el audio en ese momento.

Las tres puertas son de primera clase y el resultado de cualquiera
entra en el resto de la cadena: limpiar, analizar, traducir,
convertir o quemar.

### El flujo normal

Suelta el fichero en la página principal, deja los interruptores
como están y procesa. La app, por defecto:

- **Limpia** el subtítulo: retira publicidad, canales de Telegram
  (`t.me`), URLs, créditos de fansub y marcadores musicales (`♪`),
  conservando el diálogo y las etiquetas de formato.
- **Traduce** si el interruptor de traducción está activo, con
  Marian, en tu máquina (ver «Descargas en el primer uso»).
- **Convierte** al formato de salida elegido y guarda el resultado
  junto al original, sin sobrescribirlo.

Para ir de un vídeo a subtítulos terminados de una vez, la página
**Pipeline** encadena todo: transcripción → limpieza → analytics →
QA → traducción opcional → QA final → exportación → quemado
opcional, con el estado de cada etapa visible.

### Descargas en el primer uso (avisadas, una sola vez)

El instalador es ligero: los motores se descargan la primera vez
que se usan, con aviso previo y fijados por versión y SHA-256:

- **Transcripción (Cohere)**: el runtime CrispASR y el modelo
  (~481 MB) se descargan al transcribir por primera vez.
- **Traducción (Marian)**: el modelo del par de idiomas pedido
  (~150–175 MB) se descarga al traducir ese par por primera vez.
- **Pulido Qwen** (solo si lo activas): el modelo (~2,7 GB) y el
  runtime de llama.cpp se descargan al activarlo por primera vez.

Después, todo es local y sin red.

### Qué queda registrado

Cada ejecución entra en el historial local (página Historial,
`srt4u history`) con métricas agregadas: operación, formatos,
idiomas, motor, tiempos, éxito o tipo de error. **Nunca** se
guardan textos de subtítulos, transcripciones, medios ni claves.

### Salida

Formatos de subtítulo: `.srt`, `.vtt`, `.ass` y `.txt`, con
preservación de estilos. Y el quemado incrusta los subtítulos en
el vídeo (`.mp4`, `.mkv`, `.webm`, …) con tamaño, color y caja de
lectura ajustables; requiere FFmpeg (incluido en los binarios
publicados).

### La CLI en 60 segundos

```bash
uv run python -m application.cli analyze input.srt --json
uv run python -m application.cli qa input.srt --strict
uv run python -m application.cli process input.srt --clean --translate --target en
uv run python -m application.cli transcribe clip.mp4 --language auto
uv run python -m application.cli pipeline clip.mp4 --translate --target en -o out.srt --stats-json
```

---

## Ruta de detalle

### Ajustes: qué persiste y qué hace cada cosa

La página de Ajustes guarda su estado entre sesiones (el tema y
los interruptores de la página principal, incluidos):

- **Tema** oscuro / claro / automático e **idioma de la interfaz**
  (español, inglés, alemán, francés, italiano y chino
  simplificado, con cambio en vivo sin reiniciar).
- **Traducción**: interruptor general, idioma origen y destino.
  El origen `auto` solo vale dentro del pipeline, donde lo
  resuelve el idioma detectado por la transcripción; en
  traducción suelta, Marian pide un origen concreto.
- **Unidad de traducción de Marian** (1–3): cuántas cues seguidas
  se agrupan como una unidad de frases al traducir. Más unidad =
  más contexto y mejor registro; el defecto es **3**, el ganador
  medido sobre el corpus TED2020 (chrF 67,32 frente a 63,93 de la
  unidad 1 sobre subtítulos reales).
- **Pulido de registro (Qwen)**: capa opcional, **apagada por
  defecto**. No es otro traductor: toma la salida de Marian y
  refina su registro (formalidad, consistencia) con un modelo
  local de 4B. Como su prompt ve el original junto a cada
  borrador, también puede **restaurar fragmentos que el borrador
  omitió** (medido: 25 de 309 cues en el corpus del estudio,
  todas fieles al original). No toca tiempos ni estructura de
  cues: solo sustituye textos. Si el pulido falla, el resultado
  es la traducción de Marian intacta y el fallo queda declarado
  en las métricas (`polish_notice`).
- **Hot words**: interruptor general, dominios activos y tu
  diccionario (abajo).
- **Procesamiento en paralelo**: traducción por bloques
  multihilo para ficheros grandes.

### Transcripción en detalle

**El backend se declara, nunca se supone.** La escalera es
CUDA (con un ancho según la VRAM sondeada: una instancia por cada
~1200 MiB, máximo 3) → Vulkan en la GPU integrada → CPU. Al primer
uso, una sonda de arranque obliga al runtime a declarar su
backend en su propio log, y esa declaración — no la esperada —
es la que muestran la CLI, la API y la GUI en cada resultado. Si
un fragmento corre en un backend distinto del de la sonda, la
divergencia se anuncia en el momento y el resultado pasa a
nombrar el backend en el que corrió el trabajo. Ningún escalón es
silencioso. Las cifras definitivas de la escalera se fijarán con
la medición P0 en el portátil de referencia; hasta entonces la
regla de ancho es la medida en el estudio de ASR de escritorio.

**Idioma automático o fijado.** Con `--language auto` (el
defecto), el audio se prepara con un mapa de silencios (Silero) y
el habla se agrupa en ventanas de hasta 35 s con todos los cortes
en silencios; cada segmento lleva su idioma detectado. El habla
que el motor descarta dentro de una ventana (un inserto en otro
idioma) se re-decodifica sola y se recupera con su idioma. Con un
idioma fijado no hay detección ni rescate: todo se decodifica en
ese idioma.

**Limitación declarada: el code-switching.** Si el idioma
detectado cambia 4 o más veces en un fichero, la app avisa de que
los insertos cortos en otro idioma pueden perderse, y la
oscilación queda registrada en el resultado. Un inserto de menos
de ~800 ms de habla continua dentro de una ventana puede perderse
sin aviso: es la cota conocida del rescate.

**Dígitos.** El post-proceso solo formatea lo inequívoco: el
separador decimal pasa al del idioma (coma en es/de/fr/it, punto
en en/zh) y el «%» se separa solo en español. Los grupos de miles
conservan la forma del motor, y las pérdidas del reconocimiento
(«2 5» por «dos coma cinco») no se inventan de vuelta: son
limitación del motor, declarada.

**Chino simplificado.** Está soportado en transcripción y en
traducción (pares en→zh y zh→en). Su segmentación es funcional y
aproximada: sin espacios entre palabras, los cortes se apoyan en
la puntuación y las pausas más que en las frases.

**Modelos y cachés.** Todo vive en el directorio de
configuración, en subcarpetas por motor (`cohere`, `marian`,
`polish`). Las variables `SRT4U_COHERE_DIR`, `SRT4U_COHERE_BIN`,
`SRT4U_COHERE_MODEL`, `SRT4U_MARIAN_DIR` y `SRT4U_POLISH_DIR`
reubican o sustituyen piezas. Una caché solo se acepta si su
SHA-256 coincide con el fijado.

### Hot words en detalle

Dos capas con precedencia:

- **El diccionario interno verificado** viene con la app (la
  semilla son las reglas v2 del estudio de hot words, admitidas
  entrada a entrada por su batería de daño colateral). No se
  edita desde la app.
- **Tu diccionario** se edita en Ajustes, por idioma y dominio
  opcional, y manda sobre el interno en tu capa. Una entrada con
  forma oída («se oye X, debe decir Y») sesga y corrige; sin
  forma oída, la entrada es un término solo de sesgo.

El mecanismo es dual: la lista de sesgo alimenta la decodificación
(`--hotwords` por idioma; en automático, la unión de diccionarios
activos) y la capa correctora actúa después, sobre el texto ya
cosido, por tramo de idioma. Cada corrección queda **registrada**
en el resultado (`hotword_fires`: regla, capa, forma oída, forma
correcta y tiempos) y la API lo expone igual. Solo sesgan nombres
y términos: las reglas ancladas de palabra común nunca sesgan.

La lista de sesgo por decodificación va acotada a **100 términos
— un techo interino**, con prioridad dominio → usuario → interno.
La medición de escala con binario real (10/100/500 términos) que
fijará el techo definitivo es opt-in y queda pendiente de la
sesión del portátil; si a 500 degrada, el diccionario activo se
acotará por dominio con esa medición como evidencia. Hoy el
diccionario interno cubre el par medido es/en; en otros idiomas
la capa es inerte.

En la CLI: `--no-hotwords` apaga sesgo y corrección, y
`--hotword-domain NOMBRE` (repetible) activa un dominio por
corrida.

### Traducción en detalle

Marian es la **única** ruta de traducción. El catálogo son 24
pares dirigidos: en→{es,de,fr,it,zh,ru}, es→{en,de,fr,it,ru},
de→{en,es,fr,it}, fr→{en,es,de,ru}, it→en, ja→en, ko→en, zh→en,
ru→en. Fuera de ese conjunto no hay conversión verificable:
Marian responde con un error de configuración que nombra los
pares soportados. **No hay fallback**: si Marian falla, el error
tipado se ve — nunca una caída silenciosa a otra ruta (los
proveedores remotos salieron del producto; un ajuste antiguo que
nombre uno se resuelve a Marian al cargar).

Las unidades nunca cruzan un final de frase; si el reparto de una
unidad dejara una cue vacía, esa unidad se retraduce cue a cue.
El dispositivo de inferencia (CUDA float16 o CPU int8) se declara
en el log en cada carga.

### Las herramientas, una a una

- **Extraer incrustados** (`extract`): sonda las pistas de texto
  del contenedor. Una sola pista → se extrae sin preguntar;
  varias → la marcada por defecto en el contenedor, si no la
  primera, y la salida **declara** qué pista se usó y cómo
  cambiarla (`--track`, `--list`). Las pistas de imagen se
  detectan y se nombran, pero no se extraen: no hay OCR. La
  salida por defecto conserva el formato nativo de la pista;
  `--format` fuerza srt/vtt/ass/txt.
- **Retiming** (`process --shift-ms`, `--scale`,
  `--fps-from/--fps-to`; tarjeta en Convertir): desplaza todas
  las cues ±ms, escala los tiempos o convierte el framerate
  (23,976 ↔ 25 fps) con aritmética racional exacta.
- **Unir y partir** (`merge`, `split`): unir encadena ficheros
  (cada uno empieza donde termina el anterior); partir corta por
  tiempo o por número de cue. Unir lo partido devuelve el
  original.
- **Studio**: editor de tarjetas lado a lado sincronizado con el
  reproductor (clic en una cue busca el fotograma). Edita el
  texto **y los tiempos** de cada cue (inicio/fin y empujones de
  ±100 ms) y busca y reemplaza en todo el fichero, literal, con
  interruptor de mayúsculas. **No hay deshacer** a nivel de
  aplicación: guarda copias de lo que no quieras perder.
- **QA y reparación**: el QA determinista señala solapes,
  duraciones imposibles, líneas largas y numeración rota con
  umbrales profesionales. Lo que tiene un único arreglo correcto
  se repara: botón «Reparar todo lo seguro» o aviso a aviso; el
  original nunca se toca — la copia sale como
  `<nombre>_repaired.<formato>` y se re-analiza sola. Lo que no
  tiene arreglo único se informa con su motivo. En la CLI:
  `srt4u qa fichero --repair` (o `--repair-rule` /
  `--repair-finding`).
- **Quemado**: tamaño de fuente, color (blanco, amarillo, cian)
  y caja de lectura — **semitransparente, sólida o ninguna**
  (ninguna = solo el contorno del texto, sin caja) —, con
  renderizado adaptativo de 480p a 4K y saneador automático de
  solapes. Progreso real: velocidad, transcurrido y ETA.
- **Batch**: cola de ficheros con progreso por fichero y los
  mismos interruptores del flujo principal.
- **Analytics**: métricas agrupadas de contenido, tiempos y
  calidad (`analyze`, con salida JSON/CSV).

### La CLI completa

Once subcomandos, sin arrancar la interfaz; códigos de salida
0 (bien) y 2 (error):

| Subcomando | Qué hace |
|---|---|
| `process` | limpiar, traducir y/o convertir uno o varios ficheros o directorios |
| `analyze` | métricas de contenido, tiempos y calidad (JSON/CSV) |
| `qa` | validación determinista; `--repair` repara lo seguro |
| `benchmark` | comparación reproducible de proveedores sobre un dataset fijo (herramienta offline) |
| `history` | consultar el historial local sin SQL |
| `transcribe` | audio/vídeo → subtítulos con Cohere local |
| `extract` | extraer una pista de subtítulos incrustada en un vídeo |
| `merge` / `split` | unir ficheros en cadena / partir por tiempo o nº de cue |
| `pipeline` | la cadena completa de medios, de vídeo a subtítulos terminados |
| `serve` | arrancar la API REST local |

`process` y `pipeline` aceptan presets JSON pequeños (claves en
[cli.md](cli.md)) y las banderas tienen la última palabra sobre
el preset. `--stats` / `--stats-json` imprimen las métricas de
traducción; `--db` y `--no-history` controlan el historial.

### La API REST

Opcional (extra `[api]`): `srt4u serve` levanta `/api/v1` con
documentación OpenAPI en `http://127.0.0.1:8000/docs`. Las
operaciones lentas (translate, process, transcribe, pipeline)
corren como jobs en memoria: `202` + sondeo de estado. Su
cancelación es la de la cola de jobs — un job en cola se
descarta; uno en curso termina en segundo plano y su resultado
se descarta —, que es **distinta** de la cancelación del
pipeline en GUI/CLI, cooperativa entre etapas.

La API **no tiene autenticación por diseño**: escucha en
loopback (127.0.0.1) por defecto. No la expongas fuera de
loopback ni de una red de confianza.

### Privacidad y red

SRT4U no tiene telemetría. El único tráfico de red son las
descargas de primer uso (runtime y modelos, fijados por
SHA-256) desde sus fuentes públicas. La traducción y la
transcripción son inferencia local; el historial guarda solo
métricas agregadas; el fichero de ajustes vive en tu directorio
de configuración con permisos restrictivos (0600 en POSIX).

### Las dos distribuciones dan lo mismo

SRT4U corre en Python puro o con el motor compilado (el
«sándwich»: Blood en Linux/macOS, su gemelo Rust en Windows)
para el núcleo de subtítulos. El motor solo entra si pasa su
puerta de paridad byte a byte contra el Python, y si falta, el
Python calcula el mismo resultado: la salida no depende de la
distribución. La receta de compilación vive en
[BUILDING.md](../BUILDING.md).

### Limitaciones declaradas (recopilación)

- **Code-switching**: con 4+ cambios de idioma detectados la app
  avisa; un inserto de menos de ~800 ms de habla puede perderse.
- **Dígitos**: solo se formatea la lectura inequívoca; las
  pérdidas del reconocimiento no se reparan.
- **Hot words**: techo de sesgo interino (100 términos) hasta la
  medición de escala en el portátil; diccionario interno solo
  es/en por ahora.
- **Escalera de backend**: cifras definitivas pendientes de la
  medición P0 en el portátil de referencia; la regla vigente es
  la medida en el estudio.
- **Traducción**: solo los 24 pares del catálogo de Marian; el
  origen `auto` suelto no es válido (el pipeline sí lo resuelve).
- **Transcripción**: sin diarización, sin hablantes, sin
  streaming. La cancelación es cooperativa: el fragmento en
  curso termina antes de abortar.
- **macOS**: solo Apple Silicon (arm64); los Mac Intel no están
  soportados.
- **Studio**: sin deshacer a nivel de aplicación.

### Guías por área

[cli.md](cli.md) · [api.md](api.md) ·
[transcription.md](transcription.md) · [providers.md](providers.md) ·
[pipeline.md](pipeline.md) · [database.md](database.md) ·
[analytics.md](analytics.md) · [qa.md](qa.md) ·
[benchmarking.md](benchmarking.md) ·
[benchmark_analysis.md](benchmark_analysis.md) ·
[testing.md](testing.md) ·
[dependency-locking.md](dependency-locking.md)
