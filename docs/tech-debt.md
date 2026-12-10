# Deuda técnica y veredictos (hardening final)

Aceptado conscientemente para la release candidate. Nada de aquí bloquea;
cada punto indica por qué no se toca. Revisado el 2026-10-23 contra la suite
determinista (`-m "not network"`: 765 passed, 26 skipped, 3 deselected).

## Deuda cerrada (verificada por la suite)

- **Batch page síncrona** (antes punto 1): `_run_batch_processing` ya no
  procesa en el hilo UI; delega en `BatchWorker(QThread)`
  (`application/ui/main_window.py`), con el mismo contrato de cancelación
  cooperativa que `ProcessWorker`.
- **API analyze/qa síncronas** (antes punto 2): los handlers `async` de
  `analyze` y `qa` ya no ejecutan el trabajo CPU en el bucle de eventos;
  lo delegan con `asyncio.to_thread`
  (`application/api/routes/analyze.py`, `application/api/routes/qa.py`),
  así que una petición pesada no bloquea el resto de la API (bloque 5).
- **Overlap QA como warning** (antes punto 10): `passed` tolera los
  solapamientos y `strict` los frena; no es un bug. Cubierto por
  `test_detects_overlap_without_treating_touching_edges_as_overlap`,
  `test_detects_one_millisecond_overlap_but_not_consecutive_cues`,
  `test_many_cues_produce_stable_bounded_overlap_findings` y
  `test_cli_qa_strict_fails_on_warnings_and_default_still_passes`.
- **Pruebas de seguridad** (antes pendientes de reejecución): los errores y
  logs no exponen claves, cabeceras ni rutas internas. Cubierto por
  `test_no_tracebacks_or_keys_in_errors`, `test_failed_job_sanitizes_error`,
  `test_translation_logs_never_contain_api_keys_or_input_text`,
  `test_secrets_in_backend_message_are_not_exposed`,
  `test_history_schema_has_no_secret_columns` y
  `test_cross_origin_redirect_must_not_receive_the_api_key`.

## Deuda aceptada

3. **PyQt6 en `i18n_service` y `video_burner_service`**: import a nivel de
   módulo. CLI de procesamiento subtitle no crea una aplicación Qt, pero no se
   garantiza que todos los módulos de servicios/API/pipeline importen sin Qt.
   El burn-in headless importa el burner bajo demanda; en la base el extra
   desktop está instalado.
4. **Exit codes CLI**: fallo de ejecución → 1 (`process`, `pipeline`),
   QA no superado → 1, configuración/uso → 2. Intencional y documentado.
5. **Los tests `network` son integración opt-in**: el job `test` de CI (y la
   validación local) ejecutan la suite con `-m "not network"`, de modo que
   la suite primaria es determinista y no depende de servicios externos de
   traducción. Los tests marcados `network` requieren ejecución explícita.
6. **Jobs en memoria**: se pierden al reiniciar. Por diseño local (sin
   broker). Acotados en memoria por los topes de `application/api/jobs.py`
   (`DEFAULT_MAX_JOBS=200`, `DEFAULT_MAX_QUEUED_JOBS=50`).
7. **Descarga única del modelo Whisper**: requiere internet la primera vez,
   siempre anunciada con tamaño. Por diseño.
8. **Cancelación cooperativa**: la etapa de traducción termina su trabajo
   actual; transcripción y burn-in sí abortan a mitad. Documentado.
9. **Sin purga de historial**: filas agregadas diminutas; no hace falta gestión.
10. **`build_exe.bat` cubre la variante BASE**: FULL documentado con flags en
    el propio `.bat` (modelos nunca empaquetados).
11. **Hex restantes sin constante**: tras la normalización selectiva quedan
    literales con semántica propia (blancos puros de pintura, colores de
    previsualización elegibles, superficies permanentes oscuras, hover
    `#059669`). Sin equivalencia exacta en `Styles`; no se inventan
    constantes de un solo uso.

## Decisiones del hardening final (comprobado, no se toca)

- **Contrato de instalación**: `pip install .` instala la base funcional
  (GUI + CLI: PyQt6 + deep-translator); `requirements.txt` es la vía rápida
  del checkout/CI con los mismos pines; `desktop` se conserva como alias;
  `api`/`transcription`/`dev` siguen opcionales. Veredicto anterior de
  "base con cero dependencias" queda sustituido por este (test
  `test_install_contract_base_has_desktop_stack`).
- **`translation_failures` del pipeline** registra fallos reales
  (`PipelineResult.translation_failures`), nunca `number_of_cues`.
  Regresión cubierta en `test_history_partial_translation_failure_count`.
- **Gap icono/texto de la navegación** lo define el QSS `nav-btn`, sin
  espacios literales (`test_nav_labels_have_no_layout_whitespace`).
- **FFmpeg de los builds fijado por versión**: los tres jobs descargan el
  mismo tag (`b6.1.1`) de `eugeneware/ffmpeg-static` vía `FFMPEG_VERSION`.
  Se descartó `yt-dlp/FFmpeg-Builds` porque sus `autobuild-*` se purgan a los
  ~14 días (fijar uno habría producido un 404 en semanas) y la etiqueta
  `latest` no es reproducible. El build se validó antes de fijarlo: estático
  x86-64/PE32+ con `--enable-libass` y filtro `ass`, y un burn-in real sobre
  vídeo con subtítulos renderizados. `appimagetool` (que forma parte del
  AppImage publicado) también quedó fijado (`APPIMAGETOOL_VERSION`) porque iba
  por `continuous`. Lo vigila `test_ci_pins_static_ffmpeg_version`.
- **`srt4u.desktop` del repo** es launcher del checkout (rutas relativas);
  las distribuciones instalan su propio launcher (AppImage: `Exec=SRT4U`).
- **Fuente multiplataforma**: `Styles.ui_font()` (Segoe UI solo en Windows,
  fuente general del sistema en Linux/macOS); sin fuentes empaquetadas.
- **Reproductor**: el icono play/pause se sincroniza con `playbackState`
  (cubre fin/error); arrastrar volumen sale de mute; reset visual al cargar
  vídeo nuevo.
- **Errores de UI**: rutas internas y stderr de FFmpeg no se muestran; la
  información técnica queda en el log. La regresión API de fallos parciales
  comprueba un fallo entre tres cues y el recuento guardado en historial.

## Veredictos (comprobado, no se toca)

- Sin imports circulares conocidos; el dominio no importa FastAPI/Pydantic.
  `i18n_service` y `video_burner_service` requieren PyQt6.
- Errores normalizados de proveedores protegen credenciales; los errores
  de subprocess y de escritura no se interpolan en mensajes UI (seguridad
  reejecutada en este entorno el 2026-10-23; ver "Deuda cerrada").
- Fallback sin ciclos (cadena acotada a 8, error ante repetición);
  `max_retries` acotado en API (0–10) y no negativo en servicios/CLI.
- Temporales API siempre eliminados (incluido cancel en cola vía `on_drop`;
  la exportación pipeline usa temporal hermano y no expone rutas internas).
- SQLite: migraciones v1→v2→v3 (la v3 añade `parse_issues`), `record_safely`
  nunca rompe ejecución, sin
  transcript/audio/vídeo/claves (tests lo afirman para transcription y
  pipeline), GUI/CLI/API aíslan errores con `HistoryError`.
- OpenAPI con 13 paths; jobs con 404/409 y proyección sin campos internos.
- La suite normal incluye pruebas de imports Qt-free limitadas al CLI
  (analyze/qa) y del hint del extra de transcripción; no se afirma una prueba
  completa de wheel sin Qt para todos los módulos.
