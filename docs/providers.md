# Providers de traducción y métricas

La coordinación de traducción es headless y no depende de PyQt6. `TranslationService` resuelve un identificador con `ProviderRegistry`, ejecuta el provider y ofrece:

- `translate_text(...) -> str`: API existente que se conserva para GUI, procesamiento y clientes actuales.
- `translate_with_metrics(...) -> TranslationResult`: resultado estructurado para código nuevo.
- `last_result` / `last_error`: estado del último llamado del hilo actual, compatible con el procesamiento paralelo.

## Arquitectura existente

```text
SubtitleService / GUI / CLI
          ↓
   TranslationService
          ↓
   ProviderRegistry
     └── MarianProvider (local, el único)
```

Marian es la única ruta de traducción: los providers remotos (Google, DeepL y el compatible con OpenAI, con sus alias `llm`/`ollama`) se retiraron del producto el 2027-01-02 por decisión de Miguel, y la traducción es cien por cien local. La resolución tiene una única fuente de verdad: `ProviderRegistry`, donde Marian se registra a sí mismo al importarse. La CLI pasa el identificador tal cual al servicio, que conserva `requested_provider` en las métricas. Pedir un provider no registrado es un error de configuración tipado (la API responde 422), nunca una caída silenciosa a otra ruta. Agregar un nuevo proveedor requiere implementar `TranslationProvider` y registrarlo una vez.

## Marian: el provider local por defecto

Desde P4 (2027-01-01), **Marian es el provider por defecto en todas las superficies** (GUI, CLI, API y pipeline). Es traducción local con CTranslate2 sobre modelos opus-mt de Helsinki-NLP, un modelo por par de idiomas, y vive en `application/services/translation_marian.py` — el único módulo que importa `ctranslate2`/`sentencepiece` (extra `[translation]` de `pyproject.toml`, que las builds empaquetadas instalan).

**Entrega de modelos.** Los modelos no se empaquetan: cada par se descarga en el primer uso, con el mismo patrón que Cohere — revisión fijada y SHA-256 fijado por fichero (`model.bin`, `config.json`, `shared_vocabulary.json` o `shared_vocabulary.txt` según el par, `source.spm`, `target.spm`), anuncio previo al usuario (evento `downloading` con progreso) y aceptación de la caché solo si el marcador `install.json`, los tamaños y un re-hash de `model.bin` coinciden. El directorio es `SRT4U_MARIAN_DIR` si está definido; si no, `<directorio de configuración>/marian`, un subdirectorio por par. Un cambio de revisión o de hash en el catálogo **es** un cambio de motor.

**Catálogo y frontera.** 24 pares dirigidos con conversión CTranslate2 verificada mecánicamente (repo, revisión y hashes reales): en→{es,de,fr,it,zh,ru}, es→{en,de,fr,it,ru}, de→{en,es,fr,it}, fr→{en,es,de,ru}, it→en, ja→en, ko→en, zh→en, ru→en (~150–173 MB por par). Fuera de ese conjunto no existe conversión verificable y Marian responde con un error de configuración que nombra los pares soportados; no hay otra ruta de traducción a la que caer. El idioma origen `auto` no es válido para Marian (no detecta idioma): el pipeline lo resuelve antes con el idioma detectado por la transcripción, y en traducción suelta el error lo dice explícitamente. Origen y destino iguales tras normalizar devuelven el texto intacto, sin descargar nada.

**Unidad de traducción.** Marian no traduce cue a cue: agrupa cues consecutivos en **unidades de frases** de hasta `marian_unit_size` cues (clave de configuración, 1–3, editable en Ajustes y con `--marian-unit` en la CLI) sin cruzar un final de frase, traduce la unidad como una sola cadena y reparte el resultado entre los cues de forma proporcional. Si el reparto dejara un cue vacío, la unidad se retraduce cue a cue. La medición M-2 (P4, 2027-01-01, CPU int8 en la VM, método chrF del estudio) fijó el default: sobre el corpus TED2020 con entrada alineada por frases, las tres unidades dan chrF 68,30 (las unidades nunca cruzan un final de frase, así que la entrada alineada no las distingue; ese 68,30 reproduce el 68,23 del estudio medido en CUDA float16). Sobre la entrada con forma de subtítulos reales — las mismas 309 frases troceadas en 944 cues de ~8 palabras con cortes a mitad de frase — la unidad manda: **unidad 1 → 63,93; unidad 2 → 66,36; unidad 3 → 67,32**, con tiempos prácticamente empatados (27,0 / 24,6 / 24,4 s). El default medido es **3**.

**Dispositivo declarado.** En cada carga, el log declara el dispositivo y el tipo de cómputo efectivos (CUDA float16 si hay GPU CUDA; CPU int8 en caso contrario) — el mismo principio que el backend declarado de Cohere: nada de degradación silenciosa.

**Sin fallback.** Ningún provider tiene entrada en `DEFAULT_FALLBACKS` (el mapa por defecto está vacío): si Marian falla, el error tipado se ve. Los fallbacks solo existen como configuración explícita por instancia del servicio, ejercida en la suite con providers de prueba.

## Pulido de registro con Qwen (P4b): una capa, no un provider

Desde P4b (2027-01-02), la salida de Marian puede pasar por una **capa opcional de pulido de registro** con un LLM local. No es un provider: no traduce desde cero, no es elegible como motor y nunca sustituye a Marian. Vive en `application/services/translation_polish.py` y corre dentro de `SubtitleService.translate_subtitles`, después de la reconstrucción determinista y solo sobre los cues que Marian tradujo sin fallar.

**Activación.** Desactivada por defecto (`polish_enabled: false`). Se activa en Ajustes (interruptor dentro de la tarjeta de Marian), con `--polish` en la CLI (`process` y `pipeline`; `--no-polish` la apaga) y queda registrada en las métricas de la traducción (`polish_applied`, `polish_model`, `polish_backend`, `polish_cues`, `polish_notice`), que la API expone igual que el resto de métricas. Solo se aplica cuando el motor efectivo es Marian; con cualquier otro provider la capa se salta y lo declara (`skipped`) — desde la retirada de los remotos, Marian es la única ruta, así que ese salto es inalcanzable en el producto y se conserva como declaración del contrato.

**Entrega.** El runtime es **llama.cpp b13368** (el build exacto del estudio de traducción) servido por `llama-server`, y el modelo es **Qwen3.5-4B Q4_K_M** de `unsloth/Qwen3.5-4B-GGUF` (revisión `e87f1764…`, 2.740.937.888 bytes, SHA-256 `00fe7986…`). Nada se empaqueta: runtime y modelo se descargan la primera vez que se activa la capa, con el patrón de Cohere/Marian — SHA-256 y tamaño fijados por plataforma (siete variantes de runtime; las variantes CUDA incluyen además el paquete `cudart` del propio release, porque sin él el binario cae a CPU en silencio), descarga a `.part` verificada por hash y marcador `install.json`. Los directorios son `SRT4U_POLISH_DIR` si está definido; si no, `<directorio de configuración>/polish`. Un cambio de revisión o de hash **es** un cambio de motor.

**Cómo pule.** La configuración medida del estudio (L4-C): bloques de 12 cues, con el bloque anterior (original y pulido) como contexto, temperatura 0 y un prompt que presenta cada cue como línea numerada con su original y su borrador de Marian; el modelo devuelve las líneas pulidas numeradas y la capa las casa por número. Una línea ausente, vacía o que repite el original en inglés deja esa cue con su borrador de Marian, y el informe cuenta las pulidas sobre el total (`polished_cues` de `total_cues`), así que las conservadas se saben por diferencia. Como el prompt presenta el original junto a cada borrador, la capa puede además **restaurar fragmentos del original que el borrador de Marian había omitido**: en el corpus medido, 25 de 309 cues pulidas ganaron frases así, todas fieles al original y ninguna inventada. Esa completitud forma parte declarada de lo que la capa hace, no un efecto oculto. Los tiempos y la estructura de cues no se tocan nunca: la capa solo sustituye textos.

**Backend declarado.** El log de `llama-server` (arrancado con `-lv 4`, el nivel al que esas líneas llegan al log) declara dónde quedó colocado el modelo: las líneas `offloaded N/M layers to GPU` y los buffers por dispositivo (`CUDA0 model buffer size`, `CPU_Mapped …`). Cero capas descargadas declara CPU; la descarga completa declara el acelerador que sostiene un buffer del modelo; una descarga parcial no declara nada y la capa falla con error tipado. Esa declaración es la que vale: viaja al informe, a las métricas y a las superficies. Si lo declarado difiere de la variante instalada, la corrida sigue con el backend declarado como titular y la divergencia queda registrada (`backend_diverged`).

**Sin fallback silencioso.** Si el pulido falla — descarga, arranque del servidor o generación — el resultado es la traducción de Marian **intacta** y el fallo queda declarado en el informe (`status: failed` con su motivo) y en las métricas (`polish_notice`). Nunca hay una caída a un provider remoto ni un texto a medias sin marcar.

**Medición.** Sobre el corpus del estudio de traducción (TED2020 EN→ES, 309 cues), con su propio script de métricas y su salida de Marian preservada como entrada: Marian solo reproduce al decimal las cifras de similitud del estudio (chrF 68,23, BLEU 46,76; 21 cues con «usted» explícito); con el pulido aplicado por el código del producto: **chrF 67,57 (−0,66), BLEU 44,87 y «usted» explícito 21 → 10 cues**, sin cues vacías ni idénticas al original, 309/309 pulidas. La consistencia terminológica se compara apareada dentro de una misma corrida — **77,9 % → 76,9 % (−1,0 pt)** en la corrida de la pieza — porque entre procesos la métrica tiembla ±~0,7 pt (su desempate depende de la iteración de conjuntos, sensible a la semilla de hash) y no reproduce al decimal: el estudio registró 77,0 % para Marian solo y las re-ejecuciones sobre el mismo fichero preservado dan 76,7–78,2 %. Es el mismo perfil que el estudio midió para su configuración L4-C (chrF −0,81 y «usted» → 1): el pulido cambia una cantidad pequeña y medida de similitud con la referencia por normalización del registro, y es más conservador que la re-traducción del estudio porque edita el borrador de Marian en vez de traducir de nuevo. Amplitud de esta medición: CPU de la VM compartida (3,3 cues/min con las cargas del servidor incluidas — no representativa de una máquina de usuario), corridas por rebanadas con el contexto reiniciado en 4 de 25 fronteras de bloque, y backend CPU declarado; la velocidad y el backend GPU en hardware real quedan para la sesión de medición en el portátil, como el resto de la cadena.

## Crear y registrar un provider

```python
from application.services.translation_providers import (
    ProviderRegistry,
    ProviderResponse,
    TranslationProvider,
)

class ExampleProvider(TranslationProvider):
    name = "example"
    model = "example-v1"

    def translate(self, text, source_language, target_language, *, context=None):
        # Realizar la llamada al backend y lanzar errores TranslationProviderError.
        return call_example_backend(text, source_language, target_language)

    def translate_detailed(self, text, source_language, target_language, *, context=None):
        translated = self.translate(text, source_language, target_language, context=context)
        return ProviderResponse(translated, model=self.model)

ProviderRegistry.register("example", ExampleProvider, aliases=("example-alias",))
```

El registro es pequeño: `register(name, factory, aliases=...)`, `get(name, config_service=...)`. No hay contenedor de dependencias externo. Los providers deben evitar estado mutable por request y nunca registrar headers, credenciales ni cuerpo de traducción.

## Errores, retries y fallback

El núcleo consume errores de SRT4U: `ProviderConfigurationError`, `ProviderAuthenticationError`, `ProviderRateLimitError`, `ProviderTimeoutError`, `ProviderNetworkError`, `ProviderResponseError` y `ProviderUnknownError`. La categoría está disponible como `error_type` y la política de retry como `retryable`. No se filtran excepciones del SDK ni respuestas HTTP completas hacia logs.

Política de seguridad de `error_message`: en fallos normales de provider, `TranslationMetrics.error_message` permanece `None`; el detalle crudo del backend (que podría contener secretos o contenido) nunca se conserva. La categoría viaja en `error_type` y, cuando hay fallback, el tipo original en `fallback_error_type`. La misma invariante cubre los fallos de validación previa del propio coordinador (p. ej. texto no cadena, provider desconocido, fallback circular): `error_message` también permanece `None` y el detalle seguro generado localmente solo se registra en el log interno.

Los retries son opt-in con `TranslationService(max_retries=N)` y se limitan a errores transitorios/reintentables; el default es cero. `DEFAULT_FALLBACKS` está vacío: ningún provider trae fallback por defecto. Una instancia puede configurar los suyos pasando, por ejemplo, `fallbacks={"primary": ["backup"]}`. Cada fallback se registra como evento; las métricas contienen provider solicitado, providers usados y `fallback_used`. La activación del fallback nunca es silenciosa: además del aviso en el log, las métricas llevan `fallback_notice`, un mensaje legible que nombra el provider solicitado y el efectivo (o los intentados si todos fallan), y la API lo expone en su modelo de métricas de traducción. El fallback puede cambiar el proveedor efectivo y conviene activar `fallbacks={}` cuando se requiera fijar estrictamente una implementación.

## Métricas

`TranslationResult` contiene el texto y un `TranslationMetrics` serializable con `to_dict()`:

- provider y modelo; idiomas; cues, caracteres y palabras de entrada/salida;
- duración en milisegundos, éxito, tipo/mensaje de error, retries y fallback (`fallback_used` y, cuando se activa, el aviso legible `fallback_notice`; `null` si no hubo fallback);
- tokens de entrada/salida/total cuando el endpoint los devuelve;
- `estimated_cost`, que permanece `null` hasta que exista un cálculo basado en tarifas fiables.

Los tokens y coste no se inventan: Marian no reporta tokens, así que quedan `null`. `SubtitleService.translate_subtitles()` agrega las métricas por cue en `last_translation_metrics`; `ProcessingResult.translation_metrics` las transporta para flujos completos, sin alterar `ProcessingStats`. `duration_ms` agregado es wall-time del lote (tiempo total transcurrido medido con `perf_counter` alrededor de la traducción), no la suma de latencias por cue; en paralelo la suma sobrestimaría el tiempo real percibido por el usuario. Las latencias por cue existen en cada `TranslationMetrics` individual previo a la agregación. No es una métrica de benchmark ni de facturación.

## Configuración y seguridad

La traducción no usa claves de API: no hay ningún secreto de provider que guardar. Un `settings.json` escrito antes de la retirada puede conservar claves inertes de los providers remotos (`deepl_api_key`, `openai_api_key`, …): nada las lee y el archivo no se reescribe por ello. Si `preferred_engine` nombra un provider retirado, la GUI lo resuelve a Marian al cargar (corrección benigna declarada, el patrón de la retirada de Whisper). El archivo vive en el directorio de configuración de usuario. En POSIX, las escrituras configuran permisos de directorio `0700` y archivo `0600`; en Windows se conserva la ACL heredada del directorio de usuario.

Los logs describen provider, modelo, duración, reintentos, fallback y categorías de error; no incluyen claves ni texto traducido. Evitar pegar credenciales reales en pruebas, issues o repositorios.

## Pruebas

Provider y servicio se prueban con `pytest` y dobles registrados en el registry; el conjunto normal no hace requests de red:

```bash
python -m pytest -q tests/test_translation_providers.py tests/test_translation_marian.py -m "not network"
python -m ruff check application/services tests/test_translation_providers.py
python -m ruff format --check application/services tests/test_translation_providers.py
```

La GUI continúa usando `engine` y la API string existente, mientras futuras APIs/benchmarks pueden serializar `TranslationResult.to_dict()` sin depender de Qt.
