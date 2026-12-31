# Spike de ports D1/D2/D3 a Blood/Rust — informe

**Pregunta del spike:** ¿pueden las tres piezas de la serie de funciones
de la auditoría (D1 retiming, D2 extracción de incrustados, D3
unir/partir) vivir en Blood con paridad byte a byte contra su Python, y
qué rinden? ¿Alguna necesita caer a Rust, y con qué evidencia?

**Respuesta corta:** las tres viven en Blood con paridad completa.
Ninguna cayó a Rust: ninguna chocó con un límite de expresividad ni de
rendimiento que Rust tuviera que cubrir. El Python queda intacto como
implementación vigente y oráculo; este spike no migra nada — la
decisión vuelve a Miguel con estas cifras.

Todo el código vive en esta carpeta como programas Blood autónomos
(paquetes `blood`, binarios ignorados por git), cada uno con su
`harness.py` re-ejecutable con un comando que corre la misma batería
contra el oráculo Python y contra el port y compara las salidas
completas. Entorno de medición: esta VM, builds `--release` de Blood
0.0.25, medianas (9 corridas en núcleo, 7 en pared), mismo corpus en
ambos lados, checksums de salida idénticos donde aplica.

## D1 — Retiming

- **Lenguaje: Blood.** Aritmética racional exacta reproducida sin
  bignum: Blood 0.0.25 no tiene `i128`, así que el port lleva una
  aritmética ancha hecha a mano (par hi/lo de u64, multiplicación por
  mitades de 32 bits, división restauradora) que cubre la
  multiplicación numerador×ms y la reducción sin salir del par. La
  gramática de factores es la gramática **ASCII** de `Fraction` de
  CPython, sondeada caso a caso (signo, exponente, `.5`, `5.`,
  guiones bajos PEP 515, forma `a/b`); CPython acepta además dígitos
  y espacios Unicode, que el port rechaza — fuera de cualquier tecleo
  real de factores. El redondeo es half-up exacto como el del
  producto.
- **Paridad: 428/428 casos en dominio, byte a byte** (factores, pares
  fps, cues — incluidos los dorados de `tests/test_retiming.py`, una
  batería diferencial aleatoria con semilla fija y estrés del camino
  ancho — y ficheros completos vía `process_subtitles`).
  **Las divergencias viven en dos fronteras, ambas con rechazo
  tipado (`ERROR`), nunca un valor envuelto ni truncado:** (1) los
  factores — los runs de dígitos del literal y su mantisa decimal
  deben caber en u64 **antes** de la reducción, así que el port
  rechaza también literales cuyo valor reducido sí cabría (p. ej.
  `18446744073709551616/2`); la batería declara 4 casos más allá,
  todos bignum (`1e100`, `1e20`, un entero de 30 dígitos y un
  denominador 10²⁰), que Python acepta por precisión arbitraria;
  (2) el resultado sobre la ruta de cues debe caber en i64 (±292
  millones de años en milisegundos). Ningún factor real de retiming
  (tecleado por una persona o un par de fps) vive en ninguna de las
  dos; ambas están declaradas en su paquete.
- **Rendimiento** (transformación sobre 200.000 cues, mediana de 9):
  Blood **234,7 ms** vs Python **504,6 ms** → **2,15×**. Pared
  fichero→fichero con 20.000 cues (mediana de 7, arranque incluido):
  **0,081 s vs 0,870 s → 10,7×** — la pared incluye el coste fijo de
  arranque e imports de Python (~0,8 s); la cifra comparable de la
  transformación es la del núcleo.
- **Ronda del crítico fresco (31 dic): paridad VERDE y rendimiento
  sostenido; tres precisiones documentales aplicadas.** El crítico
  re-ejecutó la batería entera (428/428), localizó la frontera con
  exactitud (concuerda hasta 2⁶⁴−1 y desde ahí el port rechaza, no
  discrepa en silencio) y pasó un fuzz propio de 300 pares de fps
  sin divergencias. Sus hallazgos fueron de declaración, no de
  código: la frontera de factores estaba redactada sobre el valor
  *reducido* cuando la implementada actúa *antes* de reducir
  (MEDIUM-1), el informe omitía la segunda frontera, la del
  resultado en i64 (LOW-1), y la gramática reproducida es la ASCII,
  no la Unicode que CPython acepta (LOW-2). Las tres quedan
  corregidas arriba y en la cabecera del paquete. Re-verificación
  de las declaraciones corregidas por el mismo crítico: pendiente.
- **Recomendación: migrar a Blood.** Es el caso más limpio de los
  tres: aritmética pura, paridad exacta en todo el dominio real y el
  doble de rápido en el núcleo. Rust solo aportaría bignum, que el
  dominio no ejerce.

## D3 — Unir/partir

- **Lenguaje: Blood.** Port del servicio completo: parseo SRT/VTT con
  los cuatro kinds de issue del producto, la cadena de decodificación
  de ficheros (BOMs UTF-8/UTF-16LE/BE, UTF-8 estricto, fallback cp1252
  con su tabla real y desvío a lossy ante bytes indefinidos, reemplazo
  UTF-8 por subparte máxima), límite de 25 MiB, validación de orden con
  el error tipado `cues_out_of_order`, y merge/split con el orden de
  chequeos exacto del Python. Los errores tipados viajan en structs
  resultado en vez de excepciones, **con su mensaje humano dinámico
  reproducido al carácter** (basenames, conteos, listas de
  formatos), como en D2. La comparación «salida ≠ entrada» va por
  `Fs.resolve`, el `realpath` de Blood: absolutiza contra el CWD,
  colapsa `.`/`..` y resuelve symlinks en cada componente, también
  con la cola aún inexistente — sin frontera de rutas en POSIX
  (`normcase` es la identidad ahí).
- **Paridad: 248/248 casos byte a byte** (merge 27 + split 31 +
  rutas 10 + `parse_split_time` 30 + aleatorios sembrados 150), con
  las líneas de error completas — tipo y mensaje — comparadas en
  cada rechazo, incluida la propiedad **unir(partir(x)) == x** en
  ambas vías, las codificaciones extremas y la re-base con solape
  que clampea a 0. Portado contra el head final de la rama de D3
  (`648694c`) y **re-verificado tras la fusión de la PR #138 contra
  un checkout de `origin/main` (`feb5a24`)** — el registro
  `parity_d3.json` lo deja constado.
- **Ronda del crítico fresco (31 dic): la paridad quedó ROJA en la
  frontera de rutas y en el texto de los errores; corregida.** La
  batería declarada era real (238/238 re-ejecutados por el crítico
  contra `feb5a24`) y el rendimiento quedó sostenido con corridas
  suyas (merge 7,1–7,4×, pared 5,4×), pero demostró dos cosas fuera
  de ella: (HIGH) la frontera de rutas declarada («solo symlinks»)
  era incompleta — una salida **relativa** que nombra a una entrada
  dada en absoluto bajo el CWD también divergía, y en ese caso el
  port **sobrescribía la entrada** que el oráculo protege con
  `invalid_output`, porque la normalización textual no absolutiza
  (la misma comparación gobierna las salidas de split entre sí y
  contra la entrada); y (MEDIUM) la paridad de errores era solo de
  tipo: los mensajes dinámicos de `MergeSplitError` no existían en
  el port ni se comparaban, y la CLI del producto sí los imprime.
  Arreglos aplicados: la comparación de rutas pasa por
  `Fs.resolve` — realpath completo, verificado empíricamente
  contra `os.path.realpath` en un árbol de enlaces (fichero,
  directorio, cadena, colas inexistentes) —, con lo que la frontera
  de rutas desaparece en POSIX; las plantillas de mensaje del
  oráculo están portadas con sus datos dinámicos y la harness
  compara la línea de error completa en todos los rechazos; y la
  batería crece con 10 casos de rutas (mezclas relativo/absoluto,
  `..`, `./`, `//`, symlinks de fichero y de directorio, y los
  equivalentes de split, con guarda de bytes y de enlace sobre las
  entradas protegidas): **248/248 en verde**. Re-verificación de
  esta ronda por el mismo crítico: pendiente.
- **Rendimiento** (medianas de 9 en núcleo, 7 en pared): merge sobre
  60.000 cues (transformación + formato, entradas pre-parseadas):
  Blood **34,1 ms** vs Python **233,6 ms** → **6,9×**. Split sobre
  40.000 cues: **23,4 ms vs 137,2 ms → 5,9×**. Pared con el servicio
  completo (IO + parseo + transformación + escritura): **0,179 s vs
  0,969 s → 5,4×**.
- **Recomendación: migrar a Blood.** Es la mayor ganancia estructural
  del spike y la pieza cuya superficie arriesgada (codificaciones,
  formatos, bordes tipados) aguantó la paridad entera.

## D2 — Extracción de incrustados

- **Lenguaje: Blood, con ffmpeg como dependencia externa declarada**
  (igual que en el producto). Lo portado es el servicio entero: la
  sonda y su parser del stderr de `ffmpeg -i` (máquina de estados de
  metadatos sobre las tres expresiones regulares del producto), la
  clasificación de pistas texto/imagen/no soportada, la construcción
  exacta del argv, los mensajes de error tipados — que son superficie
  visible en la GUI y se reproducen al carácter — y la corrección del
  offset de arranque negativo. Los procesos se lanzan con
  `std.sys.Process` con los timeouts del producto (sonda 15 s,
  extracción 600 s); el stderr de la sonda se captura del payload del
  error `Nonzero`, que es como el binario reporta el exit 1 habitual
  de `ffmpeg -i`.
- **Paridad: 57/57 casos byte a byte** — 14 fixtures de sonda, 16
  casos de argv (sonda stubbeada con la técnica de los propios tests
  del producto) y 27 casos reales sobre contenedores generados:
  extracciones con el FFmpeg 9.1 del sistema **y con el estático
  7.0.2 que la app distribuye**, más seis rechazos de entrada
  comparados por la línea de error completa. El caso dorado obligado está dentro y en verde: el
  contenedor con priming AAC cuyo start es **−0,023 s** solo bajo
  7.0.2, con su contrafactual de cordura — sin `-output_ts_offset`,
  ese mismo binario deja la primera cue a **1023 ms** (el bug de
  +23 ms que la CI cazó en la pieza de producto); con la corrección,
  ambos lados extraen bytes idénticos con las cues en su sitio.
- **Ronda del crítico fresco (31 dic): la paridad quedó ROJA en un
  punto y está corregida.** El crítico re-ejecutó la batería entera
  en verde (51/51, con el dorado del priming reproducido por su
  mano), pero cazó fuera de ella una divergencia HIGH: la validación
  de entrada del port no replicaba el chequeo de existencia del
  oráculo — `os.path.isfile` antes que la extensión —, así que ante
  un fichero ausente o un directorio el mensaje tipado difería
  («FFmpeg could not read the file as media» donde el oráculo dice
  «media file not found:» seguido de la ruta). El `error_type` coincidía y
  ambos lados rechazaban, pero el mensaje es superficie de GUI y la
  afirmación «se reproducen al carácter» quedaba falsada en esa
  rama; la batería no lo veía porque sus rechazos de sonda
  comparaban solo el tipo de error. Arreglo aplicado: `probe_tracks`
  replica el orden del oráculo — existencia de fichero regular
  (stat con una resolución de symlink, como `isfile`) antes que la
  extensión, con el mensaje exacto — y la batería crece con seis
  casos de rechazo comparados por la línea de error completa vía
  `extract`: fichero ausente, ausente con extensión no soportada,
  directorio con y sin extensión, y la ampliación a línea completa
  de los casos «bogus» y «srt suelto», que antes solo comparaban el
  tipo. Con la batería ampliada, la afirmación «al carácter» queda
  sostenida también en las ramas de rechazo de entrada: **57/57 en
  verde**. Re-verificación de esta rama por el mismo crítico:
  pendiente.
- **Rendimiento:** el parser de la sonda sobre un stderr sintético de
  300 streams (mediana de 25): Blood **0,353 ms** vs Python
  **0,647 ms** → **1,8×**. La pared de extracción completa sobre el
  contenedor multi-pista (mediana de 7): **133 ms Python vs 144 ms
  Blood — empate**: el coste es el ffmpeg que ambos lados lanzan, y
  el parser es menos de un milisegundo de la operación.
- **Recomendación: migrable a Blood, pero por consolidación, no por
  velocidad.** La paridad demuestra que la lógica — incluida la
  corrección del priming — vive igual de bien en Blood; la ganancia
  sería tener el motor en un solo lenguaje, no tiempo. Es la
  prioridad más baja de las tres y la única donde «quedarse en
  Python» no cuesta rendimiento.

## Hallazgos sobre Blood 0.0.25 que deja el spike

- Sin `i128`/`u128`: la aritmética ancha se escribe a mano una vez
  (D1) y queda reutilizable; es el único sitio donde el ecosistema de
  Rust (bignum) habría ahorrado trabajo, y solo para una frontera que
  el dominio no ejerce.
- El paquete `regex` oficial y el lanzamiento de procesos con captura
  de stderr y timeout funcionan y bastaron para la pieza de
  orquestación (D2) sin salir del lenguaje.
- Detalles de lenguaje que costaron una iteración cada uno y quedan
  registrados en los paquetes: no hay `Vec.set` (actualizar =
  reconstruir), los patrones de structs con campos `priv` están
  sellados a su namespace (los `catch` cruzados se rechazan; se
  exponen envoltorios `*_opt`), y `Process.run` falla con exactamente
  {`Nonzero`, `IoError`}, sin brazo comodín posible.
- Nada de esto bloqueó una pieza: los tres ports son programas
  completos, testeados también dentro de Blood (6 + 6 + 3 tests
  propios en verde) además de contra el oráculo.

## Qué no hace este spike

No toca el producto: la rama solo añade `spikes/blood-rust-ports/`, el
Python sigue siendo la implementación vigente y el oráculo, y no se
abre PR (la CI no tiene nada que verificar: ningún fichero del árbol
del producto cambia). Si Miguel decide migrar alguna pieza, el port de
este spike es el punto de partida y su harness, la puerta de paridad
de la migración.
