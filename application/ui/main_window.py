import copy
import os
import sys
import threading
import time
from typing import List, Optional, Tuple, TypeGuard, Union, cast

from PyQt6.QtCore import QSize, Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QCloseEvent, QDesktopServices, QGuiApplication
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..logging_setup import get_logger
from ..platform_utils import open_path, reveal_path
from ..services.config_service import ConfigService
from ..services.i18n_service import get_i18n, t
from ..services.media_pipeline import (
    MediaPipeline,
    PipelineConfig,
    PipelineConfigError,
    PipelineResult,
    record_pipeline_result,
)
from ..services.subtitle_service import (
    ProcessingResult,
    SubtitleCancelledError,
    SubtitleFileTooLargeError,
    SubtitleItem,
    SubtitleService,
    ensure_local_subtitle_size,
    read_subtitle_file,
)
from ..services.transcription_models import TranscriptionResult
from ..services.transcription_providers import (
    TranscriptionCancelledError,
    TranscriptionError,
)
from ..services.transcription_service import MEDIA_EXTENSIONS, TranscriptionService
from ..services.translation_service import TranslationService
from ..version import (
    APP_AUTHOR_NAME,
    APP_GITHUB_OWNER,
    APP_GITHUB_PROFILE_URL,
    APP_GITHUB_REPO_URL,
    APP_VERSION,
)
from .burn_in_dialog import BurnInDialog, BurnInOptions, BurnInProgressModal
from .file_dialogs import ask_open_file, ask_open_files, ask_save_file
from .icons import Icons
from .lame import (
    HaloStack,
    LameButton,
    LameComboBox,
    LameFrame,
    LameLineEdit,
    LamePill,
    button_spec,
    card_spec,
    container_spec,
    sub_card_spec,
)
from .message_boxes import ThemedMessageBox
from .styles import Styles
from .widgets import (
    AcousticChamber,
    Divider,
    DropZone,
    LogoBadge,
    MetricCard,
    ModernToggle,
    NavButton,
    OptionCard,
    ProgressModal,
    SidebarThemeSeg,
    SubtitleDiffViewer,
    VideoPreviewPlayer,
    WaveformView,
    _IconTile,
)

logger = get_logger("ui")

#: How long ``closeEvent`` waits for a cooperative cancellation before deferring
#: the close: long enough for a provider call, short enough not to feel hung.
CLOSE_GRACE_SECONDS = 5.0


def _is_running_thread(candidate: object) -> TypeGuard[QThread]:
    """True when ``candidate`` is a background thread that is still running.

    Duck-typed on ``isRunning`` so the close policy can be exercised with a
    stand-in worker in tests, without ever requiring a live ``QThread``.
    """
    is_running = getattr(candidate, "isRunning", None)
    return candidate is not None and callable(is_running) and bool(is_running())


def _make_kicker(text: str) -> QLabel:
    """Section kicker per the design: 10.5px, uppercase, primary, tracked."""
    label = QLabel(text.upper())
    label.setStyleSheet(
        f"font-size: 10.5px; font-weight: 700; letter-spacing: 1.2px;"
        f" color: {Styles.PRIMARY};"
    )
    return label


def _nav_label(key: str) -> str:
    """Sidebar label text.

    The icon/text gap is owned by the ``nav-btn`` QSS padding and the style,
    never by literal leading spaces in the label (layout hack removed).
    """
    return t(key)


class ProcessWorker(QThread):
    """Subtitle processing off the UI thread with cooperative cancellation.

    Deep-audit H3: this used to be cancelled with ``QThread.terminate()``,
    which killed the thread while it was inside a ``ThreadPoolExecutor``. The
    pool's ``__exit__`` never ran, its non-daemon worker threads survived the
    kill and kept calling the provider and writing to the *shared*
    ``SubtitleService``. It now uses the same ``cancel_event`` model as
    ``TranscribeWorker`` and ``PipelineWorker``, so the pool always shuts down
    cleanly and no zombie thread can write into the next job.
    """

    step_updated = pyqtSignal(str, object)
    completed = pyqtSignal(object)
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(
        self,
        service: SubtitleService,
        file_path: str,
        do_clean: bool,
        do_translate: bool = False,
        # Cleaning-only jobs leave translation untouched; these defaults keep
        # that call site from passing arguments the service would never use.
        target_lang: str = "es",
        source_lang: str = "auto",
        engine: str = "google",
        target_format: Optional[str] = None,
        parallel: bool = True,
    ) -> None:
        super().__init__()
        self.service = service
        self.file_path = file_path
        self.do_clean = do_clean
        self.do_translate = do_translate
        self.target_lang = target_lang
        self.source_lang = source_lang
        self.engine = engine
        self.target_format = target_format
        self.parallel = parallel
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        def callback(event_name: str, payload: object) -> None:
            self.step_updated.emit(event_name, payload)

        try:
            result = self.service.process_subtitles(
                file_path=self.file_path,
                do_clean=self.do_clean,
                do_translate=self.do_translate,
                target_language=self.target_lang,
                source_language=self.source_lang,
                engine=self.engine,
                target_format=self.target_format,
                parallel=self.parallel,
                progress_callback=callback,
                cancel_event=self.cancel_event,
            )
            if self.cancel_event.is_set():
                self.cancelled.emit()
                return
            self.completed.emit(result)
        except SubtitleCancelledError:
            self.cancelled.emit()
        except Exception:
            logger.exception("Failed to process the subtitle")
            self.failed.emit(t("worker.error_processing"))


class SubtitleLoadWorker(QThread):
    """Preview file read + parse off the UI thread (audit A1).

    The deepcopy of every cue rides along: copying the parsed items was
    half of the freeze this worker removes. ``failed`` carries the
    exception so the slot can tell an oversized file (typed error, clear
    message) from an unreadable one (generic message).
    """

    completed = pyqtSignal(object)
    failed = pyqtSignal(object)

    def __init__(self, service: SubtitleService, file_path: str, fmt: str) -> None:
        super().__init__()
        self.service = service
        self.file_path = file_path
        self.fmt = fmt

    def run(self) -> None:
        try:
            ensure_local_subtitle_size(self.file_path)
            content = read_subtitle_file(self.file_path)
            items = self.service.parse_subtitles(content, self.fmt)
            self.completed.emit((self.file_path, items, copy.deepcopy(items)))
        except SubtitleFileTooLargeError as exc:
            self.failed.emit(exc)
        except Exception as exc:
            logger.exception("Could not load the subtitle file")
            self.failed.emit(exc)


class FormatConversionWorker(QThread):
    """Format conversion read + parse + format + write off the UI thread (audit A1)."""

    completed = pyqtSignal(object)
    failed = pyqtSignal(object)

    def __init__(
        self,
        service: SubtitleService,
        file_path: str,
        target_format: str,
        out_path: str,
    ) -> None:
        super().__init__()
        self.service = service
        self.file_path = file_path
        self.target_format = target_format
        self.out_path = out_path

    def run(self) -> None:
        try:
            ensure_local_subtitle_size(self.file_path)
            content = read_subtitle_file(self.file_path)
            src_fmt = self.service.detect_format(content, self.file_path)
            items = self.service.parse_subtitles(content, src_fmt)
            out_content = self.service.format_output(items, self.target_format)
            self.service.write_output_file(self.out_path, out_content)
            self.completed.emit(self.out_path)
        except SubtitleFileTooLargeError as exc:
            self.failed.emit(exc)
        except Exception as exc:
            logger.exception("File conversion failed")
            self.failed.emit(exc)


class TranscribeWorker(QThread):
    """Whisper transcription off the UI thread with graceful cancellation."""

    step_updated = pyqtSignal(str, object)
    completed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(
        self,
        service: TranscriptionService,
        media_path: str,
        model: str,
        language: str,
        device: str,
    ) -> None:
        super().__init__()
        self.service = service
        self.media_path = media_path
        self.model = model
        self.language = language
        self.device = device
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        def callback(event_name: str, payload: object) -> None:
            self.step_updated.emit(event_name, payload)

        try:
            result = self.service.transcribe_file(
                self.media_path,
                provider_name="whisper",
                model=self.model,
                language=self.language,
                device=self.device,
                progress_callback=callback,
                cancel_event=self.cancel_event,
            )
            if self.cancel_event.is_set():
                self.failed.emit(t("transcribe.cancelled"))
                return
            self.completed.emit(result)
        except TranscriptionCancelledError:
            self.failed.emit(t("transcribe.cancelled"))
        except TranscriptionError as e:
            logger.warning("Transcription failed (%s)", e.error_type)
            self.failed.emit(e.error_type)
        except Exception:
            logger.exception("Unexpected failure while transcribing the media")
            self.failed.emit(t("worker.error_transcribe"))


class WhisperAvailabilityWorker(QThread):
    """Whisper availability probe off the UI thread.

    Checking availability imports faster-whisper, which can take about a
    second; the transcribe page must never pay that on the GUI thread.
    """

    availability = pyqtSignal(bool)

    def __init__(self, service: TranscriptionService) -> None:
        super().__init__()
        self.service = service

    def run(self) -> None:
        try:
            self.service.check_available("whisper")
            available = True
        except Exception as exc:  # noqa: BLE001
            logger.debug("Whisper availability check failed (%s)", type(exc).__name__)
            available = False
        self.availability.emit(available)


class BatchWorker(QThread):
    """Process a batch of subtitle files off the UI thread.

    Deep-audit-style finding (A-4): the batch used to run in the GUI thread with
    ``QApplication.processEvents()`` inside the loop. That froze the window for
    the whole batch and let the user re-enter the same stateful
    ``SubtitleService`` through the event pump. The worker reuses the exact same
    service call and the same cooperative ``cancel_event`` contract as
    ``ProcessWorker``.
    """

    row_started = pyqtSignal(int)
    #: (row, ProcessingResult | None, error label | None)
    row_finished = pyqtSignal(int, object, object)
    completed = pyqtSignal(bool)  # cancelled

    def __init__(
        self,
        service: SubtitleService,
        files: List[str],
        *,
        do_clean: bool,
        do_translate: bool,
        target_lang: str,
        source_lang: str,
        engine: str,
        parallel: bool,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        super().__init__()
        self.service = service
        self.files = list(files)
        self.do_clean = do_clean
        self.do_translate = do_translate
        self.target_lang = target_lang
        self.source_lang = source_lang
        self.engine = engine
        self.parallel = parallel
        self.cancel_event = cancel_event or threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        for row, file_path in enumerate(self.files):
            if self.cancel_event.is_set():
                self.completed.emit(True)
                return
            self.row_started.emit(row)
            if not file_path or not os.path.isfile(file_path):
                self.row_finished.emit(row, None, "file not found")
                continue
            try:
                result = self.service.process_subtitles(
                    file_path=file_path,
                    do_clean=self.do_clean,
                    do_translate=self.do_translate,
                    target_language=self.target_lang,
                    source_language=self.source_lang,
                    engine=self.engine,
                    parallel=self.parallel,
                    cancel_event=self.cancel_event,
                )
                base, ext = os.path.splitext(file_path)
                self.service.write_output_file(
                    f"{base}_processed{ext}", result.output_content
                )
                self.row_finished.emit(row, result, None)
            except SubtitleCancelledError:
                self.row_finished.emit(row, None, "cancelled")
                self.completed.emit(True)
                return
            except Exception as exc:
                logger.exception(
                    "Failed to process batch file %s (%s)",
                    file_path,
                    type(exc).__name__,
                )
                self.row_finished.emit(row, None, type(exc).__name__)
        self.completed.emit(False)


class PipelineWorker(QThread):
    """Full media pipeline off the UI thread; cooperative cancellation."""

    step_updated = pyqtSignal(str, object)
    completed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, config: PipelineConfig) -> None:
        super().__init__()
        self.config = config
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        def callback(event_name: str, payload: object) -> None:
            self.step_updated.emit(event_name, payload)

        try:
            result = MediaPipeline().run(
                self.config,
                progress_callback=callback,
                cancel_event=self.cancel_event,
            )
            if self.cancel_event.is_set() or result.cancelled:
                self.failed.emit(t("pipeline.cancelled"))
                return
            self.completed.emit(result)
        except PipelineConfigError as e:
            logger.warning("Invalid pipeline configuration (%s)", type(e).__name__)
            self.failed.emit(t("worker.error_pipeline_config"))
        except Exception:
            logger.exception("Unexpected failure in the pipeline")
            self.failed.emit(t("worker.error_pipeline_internal"))


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        Styles.load_bundled_fonts()
        # Window title is set by retranslate_ui() according to the active language
        self.setMinimumSize(980, 640)
        self._apply_initial_geometry()

        self.dark_mode = True
        self.theme_mode = "dark"
        self.config_service = ConfigService()
        self.i18n = get_i18n(self.config_service)
        self.translation_service = TranslationService(self.config_service)
        self.subtitle_service = SubtitleService(self.translation_service)
        self.transcription_service = TranscriptionService(
            self.config_service, self.subtitle_service
        )

        self.current_subtitle_path: Optional[str] = None
        self.current_media_path: Optional[str] = None
        self.transcribe_cancelled = False
        self.pipeline_input_path: Optional[str] = None
        self.pipeline_video_output: Optional[str] = None
        self.pipeline_cancelled = False
        self.last_result: Optional[ProcessingResult] = None
        self.saved_output_path: Optional[str] = None
        self._batch_running = False
        self._batch_cancelled = False
        self._batch_cancel_event = threading.Event()
        self._batch_files: List[str] = []
        self.batch_worker: Optional[QThread] = None
        self.burn_worker: Optional[QThread] = None
        self.burn_modal: Optional[BurnInProgressModal] = None

        self._setup_ui()
        self._load_config_values()
        self._apply_theme()
        self.i18n.language_changed.connect(self.retranslate_ui)
        self.retranslate_ui()

        logger.info(
            "Interface initialized (theme=%s, language=%s)",
            "dark" if self.dark_mode else "light",
            self.i18n.current_language,
        )
        if self.config_service.load_error:
            # Configuration could not be read; defaults were restored
            ThemedMessageBox.warning(
                self,
                t("alert.settings_load_error_title"),
                t(
                    "alert.settings_load_error_desc",
                    path=self.config_service.config_file,
                ),
            )

    def _apply_initial_geometry(self) -> None:
        """Adjust initial window size to available screen geometry."""
        screen = QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            width = max(980, min(1280, int(available.width() * 0.85)))
            height = max(640, min(860, int(available.height() * 0.85)))
        else:
            width, height = 1200, 780
        self.resize(width, height)

    def _setup_ui(self) -> None:
        self.central_widget = QWidget()
        self.central_widget.setObjectName("CentralWidget")
        self.setCentralWidget(self.central_widget)

        root_layout = QHBoxLayout(self.central_widget)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.sidebar = self._build_sidebar()
        root_layout.addWidget(self.sidebar)

        self.stack = HaloStack()
        self.page_home = self._build_home_page()
        self.page_preview = self._build_preview_page()
        self.page_clean = self._build_clean_page()
        self.page_convert = self._build_convert_page()
        self.page_batch = self._build_batch_page()
        self.page_settings = self._build_settings_page()
        self.page_completed = self._build_completed_page()
        self.page_about = self._build_about_page()
        self.page_history = self._build_history_page()
        self.page_transcribe = self._build_transcribe_page()
        self.page_pipeline = self._build_pipeline_page()

        # Stack order is part of the navigation contract (_switch_page).
        self.stack.addWidget(self.page_home)
        self.stack.addWidget(self.page_preview)
        self.stack.addWidget(self.page_clean)
        self.stack.addWidget(self.page_convert)
        self.stack.addWidget(self.page_batch)
        self.stack.addWidget(self.page_settings)
        self.stack.addWidget(self.page_completed)
        self.stack.addWidget(self.page_about)
        self.stack.addWidget(self.page_history)
        self.stack.addWidget(self.page_transcribe)
        self.stack.addWidget(self.page_pipeline)

        root_layout.addWidget(self.stack)
        self._switch_page(0)

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(240)

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(12, 16, 12, 12)
        layout.setSpacing(0)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        brand_row.addWidget(LogoBadge())
        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        app_title = QLabel("SRT4U")
        app_title.setStyleSheet(
            f"font-family: 'Syne'; font-size: 17px; font-weight: 800; color: {Styles.TEXT};"
        )
        self.lbl_app_sub = QLabel(t("app.subtitle"))
        self.lbl_app_sub.setStyleSheet(
            f"font-size: 11px; color: {Styles.TEXT_MUTED}; font-weight: 500;"
        )
        title_box.addWidget(app_title)
        title_box.addWidget(self.lbl_app_sub)
        brand_row.addLayout(title_box)
        brand_row.addStretch()
        layout.addLayout(brand_row)

        layout.addSpacing(14)
        layout.addWidget(Divider())

        self.nav_buttons: List[QPushButton] = []
        self.nav_group_labels: List[Tuple[QLabel, str]] = []
        groups = [
            (
                "nav.group.workflow",
                [
                    ("home", "nav.home", 0),
                    ("pipeline", "nav.pipeline", 10),
                    ("transcribe", "nav.transcribe", 9),
                    ("batch", "nav.batch", 4),
                ],
            ),
            (
                "nav.group.studio_tools",
                [
                    ("studio", "nav.translate", 1),
                    ("clean", "nav.clean", 2),
                    ("convert", "nav.convert", 3),
                ],
            ),
            (
                "nav.group.workspace",
                [
                    ("history", "nav.history", 8),
                    ("settings", "nav.settings", 5),
                    ("about", "nav.about", 7),
                ],
            ),
        ]
        for group_key, items in groups:
            group_label = QLabel(t(group_key).upper())
            group_label.setStyleSheet(
                "font-size: 9.5px; font-weight: 700; letter-spacing: 1.1px;"
                f" color: {Styles.GROUP_LABEL_DARK}; padding-left: 11px;"
            )
            group_label.setContentsMargins(0, 10, 0, 5)
            group_label.setWordWrap(True)
            layout.addWidget(group_label)
            self.nav_group_labels.append((group_label, group_key))
            for icon_name, key, page_idx in items:
                btn = NavButton(_nav_label(key))
                btn.setProperty("class", "nav-btn")
                btn.setProperty("page_index", page_idx)
                btn.setProperty("icon_name", icon_name)
                btn.setProperty("i18n_key", key)
                btn.setIcon(
                    Icons.get_icon(
                        icon_name,
                        normal_color=(
                            Styles.NAV_IDLE_ICON_DARK
                            if self.dark_mode
                            else Styles.NAV_IDLE_ICON_LIGHT
                        ),
                        active_color=(
                            Styles.NAV_ACTIVE_ICON_DARK
                            if self.dark_mode
                            else Styles.NAV_ACTIVE_ICON_LIGHT
                        ),
                        size=15,
                    )
                )
                btn.setIconSize(QSize(15, 15))
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(
                    lambda checked, idx=page_idx: self._switch_page(idx)
                )
                layout.addWidget(btn)
                layout.addSpacing(2)
                self.nav_buttons.append(btn)

        layout.addStretch()

        footer_divider = Divider()
        layout.addWidget(footer_divider)
        util_row = QHBoxLayout()
        util_row.setContentsMargins(0, 11, 0, 0)
        util_row.setSpacing(8)
        self.sidebar_theme_seg = SidebarThemeSeg()
        self.sidebar_theme_seg.set_labels(
            t("settings.theme_dark"), t("settings.theme_light")
        )
        self.sidebar_theme_seg.set_dark_active(self.dark_mode)
        self.sidebar_theme_seg.mode_selected.connect(self._set_theme_mode)
        util_row.addWidget(self.sidebar_theme_seg, 1)
        self.btn_sidebar_lang = LameButton()
        self.btn_sidebar_lang.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sidebar_lang.setFixedHeight(32)
        self.btn_sidebar_lang.set_role("container")
        lang_row = QHBoxLayout(self.btn_sidebar_lang)
        lang_row.setContentsMargins(10, 0, 10, 0)
        lang_row.setSpacing(5)
        self.lbl_sidebar_lang_icon = QLabel()
        self.lbl_sidebar_lang_icon.setPixmap(
            Icons.get_pixmap("globe", color=Styles.ACCENT, size=12)
        )
        self.lbl_sidebar_lang = QLabel(self._sidebar_lang_code())
        self.lbl_sidebar_lang.setStyleSheet(
            f"font-size: 11.5px; font-weight: 600; color: {Styles.TEXT_SUBTLE};"
        )
        lang_row.addWidget(self.lbl_sidebar_lang_icon)
        lang_row.addWidget(self.lbl_sidebar_lang)
        self.btn_sidebar_lang.clicked.connect(self._show_sidebar_lang_menu)
        util_row.addWidget(self.btn_sidebar_lang)
        layout.addLayout(util_row)

        status_row = QHBoxLayout()
        status_row.setContentsMargins(2, 10, 0, 0)
        status_row.setSpacing(7)
        self.lbl_engine_dot = QLabel()
        self.lbl_engine_dot.setFixedSize(7, 7)
        self.lbl_engine_dot.setStyleSheet(
            f"background-color: {Styles.ACCENT}; border-radius: 3px;"
        )
        self.lbl_engine_status = QLabel(self._engine_status_text())
        self.lbl_engine_status.setStyleSheet(
            f"font-size: 10.5px; color: {Styles.TEXT_MUTED};"
        )
        status_row.addWidget(self.lbl_engine_dot)
        self.lbl_engine_status.setWordWrap(True)
        status_row.addWidget(self.lbl_engine_status, 1)
        layout.addLayout(status_row)
        return sidebar

    def _sidebar_lang_code(self) -> str:
        configured = self.i18n.get_configured_language()
        if configured == "auto":
            configured = self.i18n.detect_system_language()
        return configured.split("-")[0].upper()

    def _engine_status_text(self) -> str:
        return f"{t('sidebar.engine_ready')} · v{APP_VERSION}"

    def _show_sidebar_lang_menu(self) -> None:
        menu = QMenu(self)
        configured = self.i18n.get_configured_language()
        auto_action = menu.addAction(t("topbar.lang_auto"))
        if auto_action is not None:
            auto_action.setCheckable(True)
            auto_action.setChecked(configured == "auto")
            auto_action.triggered.connect(lambda: self._apply_language_choice("auto"))
        for code, meta in self.i18n.SUPPORTED_LANGUAGES.items():
            action = menu.addAction(str(meta["native"]))
            if action is None:
                continue
            action.setCheckable(True)
            action.setChecked(configured == code)
            action.triggered.connect(
                lambda _checked=False, c=code: self._apply_language_choice(c)
            )
        menu.exec(
            self.btn_sidebar_lang.mapToGlobal(self.btn_sidebar_lang.rect().topLeft())
        )

    def _apply_language_choice(self, code: str) -> None:
        self.i18n.set_language(code, save_to_config=True)
        if hasattr(self, "cb_settings_lang"):
            self.cb_settings_lang.blockSignals(True)
            s_idx = self.cb_settings_lang.findData(code)
            if s_idx >= 0:
                self.cb_settings_lang.setCurrentIndex(s_idx)
            self.cb_settings_lang.blockSignals(False)
        self.lbl_sidebar_lang.setText(self._sidebar_lang_code())
        self._refresh_effective_language()

    def _active_workers(self) -> List[QThread]:
        """Every background thread this window currently owns."""
        found: List[QThread] = []
        for name in (
            "worker",
            "transcribe_worker",
            "pipeline_worker",
            "batch_worker",
            "burn_worker",
            "whisper_check_worker",
        ):
            candidate = getattr(self, name, None)
            if _is_running_thread(candidate) and candidate not in found:
                found.append(candidate)
        for dialog_attr in ("burn_modal", "burn_dialog"):
            dialog = getattr(self, dialog_attr, None)
            if dialog is not None:
                candidate = getattr(dialog, "worker", None)
                if _is_running_thread(candidate) and candidate not in found:
                    found.append(candidate)
        return found

    def closeEvent(self, event: Optional[QCloseEvent]) -> None:  # noqa: N802 - Qt naming
        """Refuse to let Qt destroy a running QThread.

        M11: cancel every worker cooperatively and wait; if one refuses to
        stop, refuse the close instead of terminating it.
        """
        if event is None:
            return
        if getattr(self, "_batch_running", False):
            self._batch_cancelled = True
            if hasattr(self, "_batch_cancel_event"):
                self._batch_cancel_event.set()

        workers = self._active_workers()
        if not workers:
            event.accept()
            return

        logger.warning(
            "Close requested with %s active worker(s): cancelling",
            len(workers),
        )
        for worker in workers:
            cancel = getattr(worker, "cancel", None)
            if callable(cancel):
                try:
                    cancel()
                except Exception as exc:  # noqa: BLE001 - pragma: no cover - defensive
                    logger.warning("Could not cancel a worker (%s)", type(exc).__name__)

        deadline = time.monotonic() + CLOSE_GRACE_SECONDS
        while time.monotonic() < deadline:
            if not any(worker.isRunning() for worker in workers):
                break
            QApplication.processEvents()
            time.sleep(0.02)

        still_running = [worker for worker in workers if worker.isRunning()]
        if still_running:
            logger.error(
                "Close postponed: %s worker(s) did not finish in time",
                len(still_running),
            )
            event.ignore()
            return
        event.accept()

    def _switch_page(self, page_index: int) -> None:
        self.stack.setCurrentIndex(page_index)
        # Sidebar icons update with theme: default colors in Icons are calibrated for dark background.
        active_color = (
            Styles.NAV_ACTIVE_ICON_DARK
            if self.dark_mode
            else Styles.NAV_ACTIVE_ICON_LIGHT
        )
        idle_color = (
            Styles.NAV_IDLE_ICON_DARK if self.dark_mode else Styles.NAV_IDLE_ICON_LIGHT
        )
        for btn in self.nav_buttons:
            is_active = btn.property("page_index") == page_index
            btn.setProperty("active", "true" if is_active else "false")
            icon_name = btn.property("icon_name")
            if icon_name:
                color = active_color if is_active else idle_color
                btn.setIcon(
                    Icons.get_icon(
                        icon_name,
                        normal_color=color,
                        active_color=active_color,
                        size=15,
                    )
                )
            btn_style = btn.style()
            if btn_style is not None:
                btn_style.unpolish(btn)
                btn_style.polish(btn)

    def _set_theme_mode(self, mode: str) -> None:
        self.theme_mode = mode
        if mode == "dark":
            self.dark_mode = True
        elif mode == "light":
            self.dark_mode = False
        else:
            hints = QGuiApplication.styleHints()
            scheme = hints.colorScheme() if hints is not None else Qt.ColorScheme.Dark
            self.dark_mode = scheme != Qt.ColorScheme.Light
        self._sync_theme_segmented()
        self._apply_theme()

    def _sync_theme_segmented(self) -> None:
        if not hasattr(self, "btn_theme_dark"):
            return
        self.btn_theme_dark.setChecked(self.theme_mode == "dark")
        self.btn_theme_light.setChecked(self.theme_mode == "light")
        self.btn_theme_auto.setChecked(self.theme_mode == "auto")

    def _apply_theme(self) -> None:
        # Active theme is registered in Styles so system dialogs and popups share the same colors.
        Styles.set_dark(self.dark_mode)
        Styles.retint_inline_text(self.central_widget, self.dark_mode)
        field_color = (
            Styles.FIELD_LABEL_DARK if self.dark_mode else Styles.FIELD_LABEL_LIGHT
        )
        for attr in (
            "lbl_src_lang",
            "lbl_tgt_lang",
            "lbl_engine",
            "lbl_transcribe_model",
            "lbl_transcribe_lang",
            "lbl_transcribe_format",
            "lbl_transcribe_device",
        ):
            field_label = getattr(self, attr, None)
            if field_label is not None:
                field_label.setStyleSheet(
                    f"font-size: 11.5px; font-weight: 600; color: {field_color};"
                )
        if hasattr(self, "sidebar_theme_seg"):
            self.sidebar_theme_seg.set_dark_active(self.dark_mode)
        if hasattr(self, "lbl_engine_dot"):
            dot_color = "#85D7AE" if self.dark_mode else "#146655"
            self.lbl_engine_dot.setStyleSheet(
                f"background-color: {dot_color}; border-radius: 3px;"
            )
            self.lbl_sidebar_lang_icon.setPixmap(
                Icons.get_pixmap("globe", color=dot_color, size=12)
            )
        if hasattr(self, "convert_matrix_frames"):
            self._refresh_convert_chrome()
        # The main sheet lives on the application (audit D2, 2026-12-23), so
        # top-level dialogs inherit the cascade instead of re-declaring it.
        app: Optional[QApplication] = cast(
            Optional[QApplication], QApplication.instance()
        )
        if app is not None:
            app.setStyleSheet(
                Styles.get_main_style(self.dark_mode)
                + "\n"
                + Styles.tooltip_qss(self.dark_mode)
            )
        # The global sheet overrides fixed heights set before it (critic M-02):
        # re-assert the design's 44px primary CTAs now that the sheet landed.
        for attr in ("btn_process", "btn_fast_clean", "btn_run_convert"):
            cta = getattr(self, attr, None)
            if cta is not None:
                cta.setFixedHeight(44)
        self._switch_page(self.stack.currentIndex())

    def _build_home_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)

        # Centered container to avoid excessive stretching in tiling window managers (dwm)
        container = QWidget()
        container.setMaximumWidth(860)
        container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout = QVBoxLayout(container)
        layout.setContentsMargins(34, 26, 34, 30)
        layout.setSpacing(16)

        header_row = QHBoxLayout()
        header_text = QVBoxLayout()
        header_text.setSpacing(4)
        self.lbl_home_title = QLabel(t("home.title"))
        self.lbl_home_title.setStyleSheet(
            f"font-family: 'Syne'; font-size: 26px; font-weight: 700; color: {Styles.TEXT};"
        )
        self.lbl_home_sub = QLabel(t("home.subtitle"))
        self.lbl_home_sub.setStyleSheet(f"font-size: 13px; color: {Styles.TEXT_MUTED};")
        self.lbl_home_sub.setWordWrap(True)
        header_text.addWidget(self.lbl_home_title)
        header_text.addWidget(self.lbl_home_sub)

        self.lbl_home_pill = LamePill(t("home.pill_local"))
        self.lbl_home_pill.set_kind("info")
        header_row.addLayout(header_text)
        header_row.addWidget(self.lbl_home_pill, alignment=Qt.AlignmentFlag.AlignTop)
        header_row.addStretch()
        layout.addLayout(header_row)

        self.drop_zone = DropZone()
        self.drop_zone.file_dropped.connect(self._on_file_selected)
        layout.addWidget(self.drop_zone)

        selector_card = LameFrame(card_spec)
        sel_outer = QVBoxLayout(selector_card)
        sel_outer.setContentsMargins(18, 16, 18, 16)
        sel_outer.setSpacing(12)
        self.lbl_home_kicker_lang = _make_kicker(t("home.kicker_language"))
        sel_outer.addWidget(self.lbl_home_kicker_lang)
        sel_layout = QHBoxLayout()
        sel_layout.setSpacing(18)
        sel_outer.addLayout(sel_layout)

        src_box = QVBoxLayout()
        src_box.setSpacing(6)
        self.lbl_src_lang = QLabel(t("home.source_lang"))
        self.lbl_src_lang.setStyleSheet(
            f"font-size: 11.5px; font-weight: 600; color: {Styles.FIELD_LABEL_DARK};"
        )
        self.cb_source_lang = LameComboBox()
        self.cb_source_lang.addItem(t("home.lang_auto"), "auto")
        for lang in self.translation_service.SUPPORTED_LANGUAGES:
            self.cb_source_lang.addItem(lang["name"], lang["code"])
        src_box.addWidget(self.lbl_src_lang)
        src_box.addWidget(self.cb_source_lang)

        tgt_box = QVBoxLayout()
        tgt_box.setSpacing(6)
        self.lbl_tgt_lang = QLabel(t("home.target_lang"))
        self.lbl_tgt_lang.setStyleSheet(
            f"font-size: 11.5px; font-weight: 600; color: {Styles.FIELD_LABEL_DARK};"
        )
        self.cb_target_lang = LameComboBox()
        for lang in self.translation_service.SUPPORTED_LANGUAGES:
            self.cb_target_lang.addItem(lang["name"], lang["code"])
        tgt_box.addWidget(self.lbl_tgt_lang)
        tgt_box.addWidget(self.cb_target_lang)

        engine_box = QVBoxLayout()
        engine_box.setSpacing(6)
        self.lbl_engine = QLabel(t("home.engine"))
        self.lbl_engine.setStyleSheet(
            f"font-size: 11.5px; font-weight: 600; color: {Styles.FIELD_LABEL_DARK};"
        )
        self.cb_engine = LameComboBox()
        self.cb_engine.addItem(t("home.engine_deepl"), "deepl")
        self.cb_engine.addItem(t("home.engine_google"), "google")
        self.cb_engine.addItem(t("home.engine_openai"), "openai")
        engine_box.addWidget(self.lbl_engine)
        engine_box.addWidget(self.cb_engine)

        sel_layout.addLayout(src_box)
        sel_layout.addLayout(tgt_box)
        sel_layout.addLayout(engine_box)
        layout.addWidget(selector_card)

        options_card = LameFrame(card_spec)
        options_outer = QVBoxLayout(options_card)
        options_outer.setContentsMargins(18, 16, 18, 16)
        options_outer.setSpacing(12)
        self.lbl_home_kicker_options = _make_kicker(t("home.kicker_options"))
        options_outer.addWidget(self.lbl_home_kicker_options)
        # 2x2 options grid
        grid_layout = QGridLayout()
        grid_layout.setSpacing(14)

        self.toggle_translate = ModernToggle(checked=True)
        self.toggle_preserve = ModernToggle(checked=True)
        self.toggle_clean = ModernToggle(checked=True)
        self.toggle_parallel = ModernToggle(checked=True)

        self.card_translate = OptionCard(
            t("home.translate_title"), t("home.translate_desc"), self.toggle_translate
        )
        self.card_preserve = OptionCard(
            t("home.format_title"), t("home.format_desc"), self.toggle_preserve
        )
        self.card_clean = OptionCard(
            t("home.clean_title"), t("home.clean_desc"), self.toggle_clean
        )
        self.card_parallel = OptionCard(
            t("batch.title"), t("batch.subtitle"), self.toggle_parallel
        )

        grid_layout.addWidget(self.card_translate, 0, 0)
        grid_layout.addWidget(self.card_preserve, 0, 1)
        grid_layout.addWidget(self.card_clean, 1, 0)
        grid_layout.addWidget(self.card_parallel, 1, 1)
        options_outer.addLayout(grid_layout)
        layout.addWidget(options_card)

        cta_row = QHBoxLayout()
        self.btn_process = LameButton(t("home.btn_process"))
        self.btn_process.set_role("affirmative")
        self.btn_process.setFixedHeight(44)
        self.btn_process.setIcon(
            Icons.get_icon(
                "play", normal_color="#C4EEB2", active_color="#C4EEB2", size=15
            )
        )
        self.btn_process.setIconSize(QSize(15, 15))
        self.btn_process.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_process.clicked.connect(self._start_processing)
        cta_row.addWidget(self.btn_process)
        cta_row.addStretch()
        self.lbl_home_output_note = QLabel(t("home.output_note"))
        self.lbl_home_output_note.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_FAINT};"
        )
        cta_row.addWidget(self.lbl_home_output_note)
        layout.addLayout(cta_row)
        self.cb_source_lang.currentIndexChanged.connect(
            lambda _i: self._sync_home_combo_tags()
        )
        self.cb_target_lang.currentIndexChanged.connect(
            lambda _i: self._sync_home_combo_tags()
        )
        self._sync_home_combo_tags()

        layout.addStretch()

        page_layout.addWidget(container)
        return page

    def _sync_home_combo_tags(self) -> None:
        self.cb_source_lang.set_code_tag(str(self.cb_source_lang.currentData() or ""))
        self.cb_target_lang.set_code_tag(str(self.cb_target_lang.currentData() or ""))

    def _build_preview_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(34, 26, 34, 30)
        page_layout.setSpacing(12)

        head_row = QHBoxLayout()
        head_row.setSpacing(12)
        header_text = QVBoxLayout()
        header_text.setSpacing(2)
        self.lbl_preview_title = QLabel(t("preview.title"))
        self.lbl_preview_title.setStyleSheet(
            f"font-family: 'Syne'; font-size: 26px; font-weight: 700; color: {Styles.TEXT};"
        )
        self.lbl_preview_sub = QLabel(t("preview.subtitle"))
        self.lbl_preview_sub.setStyleSheet(
            f"font-size: 13px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_preview_sub.setWordWrap(True)
        header_text.addWidget(self.lbl_preview_title)
        header_text.addWidget(self.lbl_preview_sub)
        head_row.addLayout(header_text, stretch=1)
        self.lbl_studio_pill = LamePill("", "info")
        self.lbl_studio_pill.setVisible(False)
        head_row.addWidget(self.lbl_studio_pill)
        page_layout.addLayout(head_row)

        toolbar = LameFrame(card_spec)
        tb_layout = QHBoxLayout(toolbar)
        tb_layout.setContentsMargins(12, 8, 12, 8)
        tb_layout.setSpacing(10)

        self.btn_open_orig = LameButton()
        self.btn_open_orig.set_role("neutral")
        self.btn_open_orig.setProperty("class", "btn-sm")
        self.btn_open_orig.setFixedHeight(34)
        self.btn_open_orig.setText(t("preview.btn_open"))
        self.btn_open_orig.setIcon(
            Icons.get_icon(
                "folder",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
                size=14,
            )
        )
        self.btn_open_orig.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_orig.clicked.connect(self._browse_preview_file)
        tb_layout.addWidget(self.btn_open_orig)

        self.btn_export = LameButton()
        self.btn_export.set_role("affirmative")
        self.btn_export.setProperty("class", "btn-sm")
        self.btn_export.setFixedHeight(34)
        self.btn_export.setText(t("preview.btn_save"))
        self.btn_export.setIcon(
            Icons.get_icon(
                "save", normal_color="#C4EEB2", active_color="#C4EEB2", size=14
            )
        )
        self.btn_export.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export.clicked.connect(self._export_result_file)
        tb_layout.addWidget(self.btn_export)

        self.btn_burn_in = LameButton()
        self.btn_burn_in.set_role("mint")
        self.btn_burn_in.setProperty("class", "btn-sm")
        self.btn_burn_in.setFixedHeight(34)
        self.btn_burn_in.setText(t("preview.btn_burn"))
        self.btn_burn_in.setIcon(
            Icons.get_icon(
                "flame", normal_color="#85D7AE", active_color="#85D7AE", size=14
            )
        )
        self.btn_burn_in.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_burn_in.clicked.connect(self._open_burn_in_dialog)
        tb_layout.addWidget(self.btn_burn_in)
        tb_layout.addStretch()

        self.preview_search_input = LameLineEdit()
        self.preview_search_input.setPlaceholderText(t("preview.search_placeholder"))
        self.preview_search_input.setClearButtonEnabled(True)
        self.preview_search_input.setFixedSize(210, 34)
        self.preview_search_input.textChanged.connect(self._on_preview_search_changed)
        # Typing must not run a visibility pass over every cue per keystroke:
        # the counter updates immediately and the relayout is debounced (A3).
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(150)
        self._search_timer.timeout.connect(self._apply_preview_filter)
        self._pending_search = ""
        tb_layout.addWidget(self.preview_search_input)

        self.lbl_preview_sub_counter = LamePill(t("preview.sub_count_zero"), "neutral")
        tb_layout.addWidget(self.lbl_preview_sub_counter)

        self.lbl_autoscroll = QLabel(t("preview.autoscroll"))
        self.lbl_autoscroll.setStyleSheet(
            f"font-size: 11.5px; font-weight: 500; color: {Styles.TEXT_SUBTLE};"
        )
        tb_layout.addWidget(self.lbl_autoscroll)
        self.tgl_autoscroll = ModernToggle(checked=True)
        tb_layout.addWidget(self.tgl_autoscroll)

        page_layout.addWidget(toolbar)

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setHandleWidth(8)
        splitter.setStyleSheet(f"""
            QSplitter::handle:vertical {{
                background-color: {Styles.SURFACE_RAISED};
                height: 6px;
                margin: 2px 20px;
                border-radius: 3px;
            }}
            QSplitter::handle:vertical:hover {{
                background-color: {Styles.ACCENT};
            }}
        """)

        self.video_player = VideoPreviewPlayer()
        deck_card = LameFrame(card_spec)
        deck_layout = QVBoxLayout(deck_card)
        deck_layout.setContentsMargins(14, 14, 14, 14)
        deck_layout.addWidget(self.video_player)
        self.diff_viewer = SubtitleDiffViewer()

        self.diff_viewer.subtitles_edited.connect(self._on_subtitles_edited)
        self.diff_viewer.cue_selected.connect(self.video_player.seek_to_ms)
        self.diff_viewer.count_changed.connect(self._on_preview_count_changed)
        if self.video_player.player is not None:
            self.video_player.player.positionChanged.connect(
                self._on_video_position_sync
            )

        splitter.addWidget(deck_card)
        splitter.addWidget(self.diff_viewer)
        splitter.setSizes([252, 428])
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        splitter.setChildrenCollapsible(False)

        page_layout.addWidget(splitter, stretch=1)
        return page

    def _build_clean_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        container = QWidget()
        container.setMaximumWidth(860)
        container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout = QVBoxLayout(container)
        layout.setContentsMargins(34, 26, 34, 30)
        layout.setSpacing(16)

        clean_header = QHBoxLayout()
        clean_header_text = QVBoxLayout()
        clean_header_text.setSpacing(4)
        self.lbl_clean_title = QLabel(t("clean.title"))
        self.lbl_clean_title.setStyleSheet(
            f"font-family: 'Syne'; font-size: 26px; font-weight: 700; color: {Styles.TEXT};"
        )
        self.lbl_clean_sub = QLabel(t("clean.subtitle"))
        self.lbl_clean_sub.setStyleSheet(
            f"font-size: 13px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_clean_sub.setWordWrap(True)
        clean_header_text.addWidget(self.lbl_clean_title)
        clean_header_text.addWidget(self.lbl_clean_sub)
        clean_header.addLayout(clean_header_text)
        self.lbl_clean_pill = LamePill(t("clean.pill"))
        self.lbl_clean_pill.set_kind("info")
        clean_header.addWidget(self.lbl_clean_pill, alignment=Qt.AlignmentFlag.AlignTop)
        clean_header.addStretch()
        layout.addLayout(clean_header)

        self.clean_drop_zone = DropZone()
        self.clean_drop_zone.file_dropped.connect(self._on_file_selected)
        layout.addWidget(self.clean_drop_zone)

        removes_card = LameFrame(card_spec)
        removes_layout = QVBoxLayout(removes_card)
        removes_layout.setContentsMargins(18, 16, 18, 16)
        removes_layout.setSpacing(12)
        self.lbl_clean_kicker = _make_kicker(t("clean.kicker_applies"))
        removes_layout.addWidget(self.lbl_clean_kicker)
        cards_row = QHBoxLayout()
        cards_row.setSpacing(12)
        self.clean_info_cards: List[Tuple[QLabel, QLabel]] = []
        for icon_name, icon_color, title_key, desc_key in (
            ("shield", "#A5D48B", "clean.card_spam_title", "clean.card_spam_desc"),
            (
                "check-circle",
                "#85D7AE",
                "clean.card_empty_title",
                "clean.card_empty_desc",
            ),
            (
                "file-text",
                "#FFB86A",
                "clean.card_safe_title",
                "clean.card_safe_desc",
            ),
        ):
            info_card = LameFrame(sub_card_spec)
            info_layout = QVBoxLayout(info_card)
            info_layout.setContentsMargins(14, 12, 14, 12)
            info_layout.setSpacing(6)
            icon_label = QLabel()
            icon_label.setPixmap(Icons.get_pixmap(icon_name, color=icon_color, size=15))
            title_label = QLabel(t(title_key))
            title_label.setStyleSheet(
                f"font-size: 12.8px; font-weight: 600; color: {Styles.TEXT};"
            )
            desc_label = QLabel(t(desc_key))
            desc_label.setStyleSheet(f"font-size: 12px; color: {Styles.TEXT_MUTED};")
            desc_label.setWordWrap(True)
            info_layout.addWidget(icon_label)
            info_layout.addWidget(title_label)
            info_layout.addWidget(desc_label)
            info_layout.addStretch()
            cards_row.addWidget(info_card)
            self.clean_info_cards.append((title_label, desc_label))
        removes_layout.addLayout(cards_row)
        layout.addWidget(removes_card)

        clean_cta_row = QHBoxLayout()
        clean_cta_row.setSpacing(12)
        self.btn_fast_clean = LameButton(t("clean.btn_clean"))
        self.btn_fast_clean.set_role("affirmative")
        self.btn_fast_clean.setFixedHeight(44)
        self.btn_fast_clean.setIcon(
            Icons.get_icon(
                "clean", normal_color="#C4EEB2", active_color="#C4EEB2", size=15
            )
        )
        self.btn_fast_clean.setIconSize(QSize(15, 15))
        self.btn_fast_clean.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_fast_clean.setEnabled(False)
        self.btn_fast_clean.clicked.connect(self._start_fast_clean)
        clean_cta_row.addWidget(self.btn_fast_clean)
        self.lbl_clean_cta_hint = QLabel(t("clean.cta_hint"))
        self.lbl_clean_cta_hint.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_FAINT};"
        )
        self.lbl_clean_cta_hint.setWordWrap(True)
        clean_cta_row.addWidget(self.lbl_clean_cta_hint)
        clean_cta_row.addStretch()
        self.lbl_clean_output_note = QLabel(t("clean.output_note"))
        self.lbl_clean_output_note.setStyleSheet(
            "font-family: 'JetBrains Mono', 'Consolas', monospace;"
            f" font-size: 11.5px; color: {Styles.TEXT_FAINT};"
        )
        clean_cta_row.addWidget(self.lbl_clean_output_note)
        layout.addLayout(clean_cta_row)

        layout.addStretch()
        page_layout.addWidget(container)
        return page

    def _build_convert_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        container = QWidget()
        container.setMaximumWidth(860)
        container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout = QVBoxLayout(container)
        layout.setContentsMargins(34, 26, 34, 30)
        layout.setSpacing(16)

        convert_header = QHBoxLayout()
        convert_header_text = QVBoxLayout()
        convert_header_text.setSpacing(4)
        self.lbl_convert_title = QLabel(t("convert.title"))
        self.lbl_convert_title.setStyleSheet(
            f"font-family: 'Syne'; font-size: 26px; font-weight: 700; color: {Styles.TEXT};"
        )
        self.lbl_convert_sub = QLabel(t("convert.subtitle"))
        self.lbl_convert_sub.setStyleSheet(
            f"font-size: 13px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_convert_sub.setWordWrap(True)
        convert_header_text.addWidget(self.lbl_convert_title)
        convert_header_text.addWidget(self.lbl_convert_sub)
        convert_header.addLayout(convert_header_text)
        self.lbl_convert_pill = LamePill("")
        self.lbl_convert_pill.set_kind("info")
        self.lbl_convert_pill.hide()
        convert_header.addWidget(
            self.lbl_convert_pill, alignment=Qt.AlignmentFlag.AlignTop
        )
        convert_header.addStretch()
        layout.addLayout(convert_header)

        self.convert_drop_zone = DropZone()
        self.convert_drop_zone.file_dropped.connect(self._on_file_selected)
        layout.addWidget(self.convert_drop_zone)

        conv_card = LameFrame(card_spec)
        c_outer = QVBoxLayout(conv_card)
        c_outer.setContentsMargins(18, 16, 18, 16)
        c_outer.setSpacing(12)
        self.lbl_convert_kicker = _make_kicker(t("convert.kicker"))
        c_outer.addWidget(self.lbl_convert_kicker)
        c_layout = QHBoxLayout()
        c_layout.setSpacing(14)
        self.lbl_convert_target = QLabel(t("convert.target_label"))
        self.lbl_convert_target.setStyleSheet(
            f"font-size: 12.5px; color: {Styles.TEXT_SUBTLE};"
        )
        c_layout.addWidget(self.lbl_convert_target)

        self.cb_convert_format = LameComboBox()
        for fmt_key, fmt_code in (
            ("convert.fmt_srt", "srt"),
            ("convert.fmt_vtt", "vtt"),
            ("convert.fmt_ass", "ass"),
            ("convert.fmt_txt", "txt"),
        ):
            self.cb_convert_format.addItem(t(fmt_key), fmt_code)
        self.cb_convert_format.setCurrentIndex(1)
        self.cb_convert_format.setFixedWidth(340)
        c_layout.addWidget(self.cb_convert_format)
        c_layout.addStretch()
        c_outer.addLayout(c_layout)

        matrix_row = QHBoxLayout()
        matrix_row.setSpacing(10)
        self.convert_matrix_cards: List[Tuple[QLabel, QLabel]] = []
        self.convert_matrix_frames: List[LameFrame] = []
        for ext_label, desc_key in (
            (".SRT", "convert.fmt_srt_desc"),
            (".VTT", "convert.fmt_vtt_desc"),
            (".ASS", "convert.fmt_ass_desc"),
            (".TXT", "convert.fmt_txt_desc"),
        ):
            cell = LameFrame(container_spec)
            cell_layout = QVBoxLayout(cell)
            cell_layout.setContentsMargins(12, 10, 12, 10)
            cell_layout.setSpacing(3)
            ext_widget = QLabel(ext_label)
            ext_widget.setStyleSheet(
                "font-family: 'JetBrains Mono', 'Consolas', monospace;"
                f" font-size: 12px; font-weight: 700; color: {Styles.TEXT};"
            )
            desc_widget = QLabel(t(desc_key))
            desc_widget.setStyleSheet(f"font-size: 11px; color: {Styles.TEXT_MUTED};")
            desc_widget.setWordWrap(True)
            cell_layout.addWidget(ext_widget)
            cell_layout.addWidget(desc_widget)
            matrix_row.addWidget(cell)
            self.convert_matrix_cards.append((ext_widget, desc_widget))
            self.convert_matrix_frames.append(cell)
        c_outer.addLayout(matrix_row)
        layout.addWidget(conv_card)

        convert_cta_row = QHBoxLayout()
        self.btn_run_convert = LameButton(t("convert.btn_convert"))
        self.btn_run_convert.set_role("affirmative")
        self.btn_run_convert.setFixedHeight(44)
        self.btn_run_convert.setIcon(
            Icons.get_icon(
                "convert", normal_color="#C4EEB2", active_color="#C4EEB2", size=15
            )
        )
        self.btn_run_convert.setIconSize(QSize(15, 15))
        self.btn_run_convert.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_run_convert.setEnabled(False)
        self.btn_run_convert.clicked.connect(self._run_format_conversion)
        convert_cta_row.addWidget(self.btn_run_convert)
        convert_cta_row.addStretch()
        self.lbl_convert_output_note = QLabel("")
        self.lbl_convert_output_note.setStyleSheet(
            "font-family: 'JetBrains Mono', 'Consolas', monospace;"
            f" font-size: 11.5px; color: {Styles.TEXT_MUTED};"
        )
        convert_cta_row.addWidget(self.lbl_convert_output_note)
        layout.addLayout(convert_cta_row)
        self.cb_convert_format.currentIndexChanged.connect(
            lambda _i: self._refresh_convert_chrome()
        )

        layout.addStretch()
        page_layout.addWidget(container)
        return page

    def _build_transcribe_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        container = QWidget()
        container.setMaximumWidth(860)
        container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout = QVBoxLayout(container)
        layout.setContentsMargins(34, 26, 34, 30)
        layout.setSpacing(16)

        head_row = QHBoxLayout()
        head_row.setSpacing(12)
        header_text = QVBoxLayout()
        header_text.setSpacing(2)
        self.lbl_transcribe_title = QLabel(t("transcribe.title"))
        self.lbl_transcribe_title.setStyleSheet(
            f"font-family: 'Syne'; font-size: 26px; font-weight: 700; color: {Styles.TEXT};"
        )
        self.lbl_transcribe_sub = QLabel(t("transcribe.subtitle"))
        self.lbl_transcribe_sub.setStyleSheet(
            f"font-size: 13px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_transcribe_sub.setWordWrap(True)
        header_text.addWidget(self.lbl_transcribe_title)
        header_text.addWidget(self.lbl_transcribe_sub)
        head_row.addLayout(header_text, stretch=1)
        self.lbl_transcribe_pill = LamePill(t("transcribe.pill_local"), "info")
        head_row.addWidget(self.lbl_transcribe_pill)
        layout.addLayout(head_row)

        self.lbl_transcribe_avail = QLabel()
        self.lbl_transcribe_avail.setWordWrap(True)
        layout.addWidget(self.lbl_transcribe_avail)

        media_card = LameFrame(container_spec)
        m_layout = QVBoxLayout(media_card)
        m_layout.setContentsMargins(18, 16, 18, 16)
        m_layout.setSpacing(14)
        file_row = QHBoxLayout()
        file_row.setSpacing(12)
        file_row.addWidget(
            _IconTile("transcribe", "#C4EEB2", size=40, fill="#224434", icon_size=19)
        )
        file_text = QVBoxLayout()
        file_text.setSpacing(1)
        self.lbl_transcribe_file = QLabel(t("transcribe.no_file"))
        self.lbl_transcribe_file.setStyleSheet(
            f"font-size: 14px; font-weight: 600; color: {Styles.TEXT};"
        )
        file_text.addWidget(self.lbl_transcribe_file)
        self.lbl_transcribe_file_meta = QLabel("")
        self.lbl_transcribe_file_meta.setStyleSheet(
            f"font-size: 11.8px; color: {Styles.TEXT_MUTED};"
        )
        file_text.addWidget(self.lbl_transcribe_file_meta)
        file_row.addLayout(file_text, stretch=1)
        self.btn_choose_media = LameButton()
        self.btn_choose_media.set_role("neutral")
        self.btn_choose_media.setProperty("class", "btn-sm")
        self.btn_choose_media.setFixedHeight(34)
        self.btn_choose_media.setText(t("transcribe.btn_choose"))
        self.btn_choose_media.setIcon(
            Icons.get_icon(
                "folder",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
                size=14,
            )
        )
        self.btn_choose_media.clicked.connect(self._choose_transcribe_file)
        file_row.addWidget(self.btn_choose_media)
        m_layout.addLayout(file_row)
        self.wave_chamber = AcousticChamber(WaveformView(), glow_alpha=0.09)
        self.wave_chamber.setFixedHeight(118)
        m_layout.addWidget(self.wave_chamber)
        layout.addWidget(media_card)

        opts_card = LameFrame(card_spec)
        o_layout = QVBoxLayout(opts_card)
        o_layout.setContentsMargins(18, 16, 18, 16)
        o_layout.setSpacing(12)
        self.lbl_transcribe_kicker = _make_kicker(t("transcribe.kicker_params"))
        o_layout.addWidget(self.lbl_transcribe_kicker)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(12)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        def _field(label_key: str) -> QLabel:
            label = QLabel(t(label_key))
            label.setStyleSheet(
                f"font-size: 11.5px; font-weight: 600; color: {Styles.FIELD_LABEL_DARK};"
            )
            return label

        def _field_group(label: QLabel, combo: LameComboBox) -> QWidget:
            box = QWidget()
            box_layout = QVBoxLayout(box)
            box_layout.setContentsMargins(0, 0, 0, 0)
            box_layout.setSpacing(6)
            box_layout.addWidget(label)
            box_layout.addWidget(combo)
            return box

        self.lbl_transcribe_model = _field("transcribe.model")
        self.cb_transcribe_model = LameComboBox()
        for code, name_key, tag in (
            ("tiny", "transcribe.model_tiny", "75 MB"),
            ("base", "transcribe.model_base", "142 MB"),
            ("small", "transcribe.model_small", "466 MB"),
            ("medium", "transcribe.model_medium", "1.5 GB"),
            ("large-v3", "transcribe.model_large", "3.1 GB"),
            ("turbo", "transcribe.model_turbo", "turbo"),
        ):
            self.cb_transcribe_model.addItem(t(name_key), code)
            self.cb_transcribe_model.setItemData(
                self.cb_transcribe_model.count() - 1, tag, Qt.ItemDataRole.UserRole + 1
            )
        self.cb_transcribe_model.setCurrentIndex(2)

        self.lbl_transcribe_lang = _field("transcribe.language")
        self.cb_transcribe_lang = LameComboBox()
        self.cb_transcribe_lang.addItem(t("home.lang_auto"), "auto")
        for lang in self.translation_service.SUPPORTED_LANGUAGES:
            self.cb_transcribe_lang.addItem(lang["name"], lang["code"])

        self.lbl_transcribe_format = _field("transcribe.format")
        self.cb_transcribe_format = LameComboBox()
        self.cb_transcribe_format.addItem(t("transcribe.fmt_srt_name"), "srt")
        self.cb_transcribe_format.addItem(t("transcribe.fmt_vtt_name"), "vtt")

        self.lbl_transcribe_device = _field("transcribe.device")
        self.cb_transcribe_device = LameComboBox()
        self.cb_transcribe_device.addItem(t("transcribe.device_auto"), "auto")
        self.cb_transcribe_device.addItem(t("transcribe.device_cpu"), "cpu")
        self.cb_transcribe_device.addItem(t("transcribe.device_cuda"), "cuda")

        grid.addWidget(
            _field_group(self.lbl_transcribe_model, self.cb_transcribe_model), 0, 0
        )
        grid.addWidget(
            _field_group(self.lbl_transcribe_lang, self.cb_transcribe_lang), 0, 1
        )
        grid.addWidget(
            _field_group(self.lbl_transcribe_format, self.cb_transcribe_format), 1, 0
        )
        grid.addWidget(
            _field_group(self.lbl_transcribe_device, self.cb_transcribe_device), 1, 1
        )
        o_layout.addLayout(grid)
        layout.addWidget(opts_card)

        for combo in (
            self.cb_transcribe_model,
            self.cb_transcribe_lang,
            self.cb_transcribe_format,
            self.cb_transcribe_device,
        ):
            combo.currentIndexChanged.connect(self._sync_transcribe_combo_tags)
        self._sync_transcribe_combo_tags()

        cta_row = QHBoxLayout()
        cta_row.setSpacing(12)
        self.btn_start_transcribe = LameButton()
        self.btn_start_transcribe.set_role("affirmative")
        self.btn_start_transcribe.setFixedHeight(44)
        self.btn_start_transcribe.setText(t("transcribe.btn_start"))
        self.btn_start_transcribe.setIcon(
            Icons.get_icon(
                "transcribe", normal_color="#C4EEB2", active_color="#C4EEB2", size=16
            )
        )
        self.btn_start_transcribe.clicked.connect(self._start_transcription)
        cta_row.addWidget(self.btn_start_transcribe)
        cta_row.addStretch()
        self.lbl_transcribe_cta_hint = QLabel(t("transcribe.cta_hint"))
        self.lbl_transcribe_cta_hint.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_FAINT};"
        )
        cta_row.addWidget(self.lbl_transcribe_cta_hint)
        layout.addLayout(cta_row)

        layout.addStretch()
        page_layout.addWidget(container)
        self._refresh_transcribe_availability()
        return page

    def _sync_transcribe_combo_tags(self) -> None:
        model_tag = self.cb_transcribe_model.currentData(Qt.ItemDataRole.UserRole + 1)
        if model_tag == "turbo":
            model_tag = f"1.6 GB · {t('transcribe.tag_fast')}"
        self.cb_transcribe_model.set_code_tag(model_tag or "")
        self.cb_transcribe_lang.set_code_tag(
            self.cb_transcribe_lang.currentData() or ""
        )
        fmt = self.cb_transcribe_format.currentData() or "srt"
        self.cb_transcribe_format.set_code_tag(f".{fmt}")
        device = self.cb_transcribe_device.currentData() or "auto"
        device_tag = {"auto": "auto", "cpu": "int8", "cuda": "fp16"}[device]
        self.cb_transcribe_device.set_code_tag(device_tag)
        device_name = {
            "auto": t("transcribe.device_auto"),
            "cpu": "CPU",
            "cuda": "CUDA",
        }[device]
        self.lbl_transcribe_pill.setText(
            f"{t('transcribe.pill_local')} · {device_name}"
        )

    def _refresh_transcribe_availability(self) -> None:
        worker = getattr(self, "whisper_check_worker", None)
        if worker is not None and worker.isRunning():
            return
        worker = WhisperAvailabilityWorker(self.transcription_service)
        worker.availability.connect(self._on_transcribe_availability)
        self.whisper_check_worker = worker
        worker.start()

    def _on_transcribe_availability(self, available: bool) -> None:
        try:
            from ..services.transcription_whisper import WHISPER_MODELS

            models = ", ".join(WHISPER_MODELS)
        except Exception as exc:  # noqa: BLE001
            logger.debug(
                "Could not read the Whisper model list (%s)", type(exc).__name__
            )
            models = "tiny, base, small, medium, large-v3, turbo"
        if available:
            self.lbl_transcribe_avail.setText(
                t(
                    "transcribe.avail_ok",
                    "Whisper available locally. Models: {models}. "
                    "The model is downloaded once if it is not cached.",
                    models=models,
                )
            )
            self.btn_start_transcribe.setEnabled(True)
        else:
            self.lbl_transcribe_avail.setText(
                t(
                    "transcribe.avail_missing",
                    "Whisper no instalado: python -m pip install '.[transcription]'. "
                    "Transcription is 100% local.",
                )
            )
            self.btn_start_transcribe.setEnabled(False)

    def _transcribe_media_filter(self) -> str:
        patterns = " ".join(f"*{ext}" for ext in sorted(MEDIA_EXTENSIONS))
        return f"{t('transcribe.media_filter', patterns=patterns)};;{t('dialog.all_files')}"

    def _choose_transcribe_file(self) -> None:
        chosen = ask_open_file(
            self,
            t("transcribe.choose_title", "Choose audio or video"),
            self._transcribe_media_filter(),
        )
        if chosen:
            self.current_media_path = chosen
            self.lbl_transcribe_file.setText(os.path.basename(chosen))
            size_mb = os.path.getsize(chosen) / (1024 * 1024)
            ext = os.path.splitext(chosen)[1].lstrip(".").upper()
            self.lbl_transcribe_file_meta.setText(f"{ext} · {size_mb:.1f} MB")

    def _start_transcription(self) -> None:
        # D6: one transcription at a time; a second start must not replace the
        # running worker (they would share the stateful TranscriptionService).
        worker = getattr(self, "transcribe_worker", None)
        if worker is not None and worker.isRunning():
            return
        if not self.current_media_path or not os.path.exists(self.current_media_path):
            ThemedMessageBox.warning(
                self,
                t("transcribe.file_req_title", "File missing"),
                t(
                    "transcribe.file_req_desc",
                    "Choose an audio or video file to transcribe.",
                ),
            )
            return
        try:
            self.transcription_service.check_available("whisper")
        except TranscriptionError as exc:
            self._refresh_transcribe_availability()
            ThemedMessageBox.warning(
                self,
                t("transcribe.unavailable_title", "Transcription unavailable"),
                str(exc),
            )
            return
        model = self.cb_transcribe_model.currentData() or "small"
        language = self.cb_transcribe_lang.currentData() or "auto"
        device = self.cb_transcribe_device.currentData() or "auto"

        self.transcribe_cancelled = False
        self.transcribe_modal = ProgressModal(self)
        self.transcribe_modal.cancelled.connect(self._cancel_transcription)
        self.transcribe_modal.show()

        self.transcribe_worker: Optional[TranscribeWorker] = TranscribeWorker(
            service=self.transcription_service,
            media_path=self.current_media_path,
            model=model,
            language=language,
            device=device,
        )
        self.transcribe_worker.step_updated.connect(self._on_transcribe_step)
        self.transcribe_worker.completed.connect(self._on_transcribe_completed)
        self.transcribe_worker.failed.connect(self._on_transcribe_failed)
        self.transcribe_start_time = time.time()
        self.transcribe_worker.start()

    def _cancel_transcription(self) -> None:
        self.transcribe_cancelled = True
        worker = getattr(self, "transcribe_worker", None)
        if worker is not None and worker.isRunning():
            worker.cancel()

    def _on_transcribe_step(self, step_name: str, payload: object) -> None:
        modal = getattr(self, "transcribe_modal", None)
        if modal is None or not modal.isVisible():
            return
        if step_name == "transcribing" and isinstance(payload, dict):
            count = payload.get("segments", 0)
            ratio = payload.get("ratio")
            if isinstance(ratio, float):
                modal.update_step(
                    0,
                    done=False,
                    text_override=t(
                        "transcribe.progress_pct",
                        "Transcribiendo… {count} segmentos ({pct}%)",
                        count=count,
                        pct=int(ratio * 100),
                    ),
                )
                modal.set_progress(ratio)
            else:
                elapsed = time.time() - getattr(
                    self, "transcribe_start_time", time.time()
                )
                modal.update_step(
                    0,
                    done=False,
                    text_override=t(
                        "transcribe.progress_count",
                        "Transcribiendo… {count} segmentos ({secs}s)",
                        count=count,
                        secs=int(elapsed),
                    ),
                )
                modal.set_progress(0.5)

    def _on_transcribe_completed(self, result: TranscriptionResult) -> None:
        modal = getattr(self, "transcribe_modal", None)
        if modal is not None and modal.isVisible():
            modal.accept()
        self._release_modal("transcribe_modal")
        if self.transcribe_cancelled:
            return
        output_format = (
            "vtt" if self.cb_transcribe_format.currentIndex() == 1 else "srt"
        )
        try:
            content = self.transcription_service.render(result, output_format)
        except TranscriptionError as exc:
            logger.warning(
                "Could not render the transcription (%s)", type(exc).__name__
            )
            ThemedMessageBox.critical(
                self,
                t("transcribe.render_error_title"),
                t("transcribe.error_generic"),
            )
            return
        base, _ = os.path.splitext(self.current_media_path or "transcription")
        out_path = f"{base}_transcribed.{output_format}"
        try:
            self.subtitle_service.write_output_file(out_path, content)
            self.saved_output_path = out_path
        except Exception:
            logger.exception("Could not save the transcription")
            ThemedMessageBox.critical(
                self,
                t("alert.save_error_title"),
                t("alert.save_error_desc", err="write error"),
            )
            return
        self.last_result = None
        items = self.transcription_service.to_subtitle_items(result)
        self.video_player.set_subtitles(items)
        self.card_lines.set_value(str(len(items)))
        self.card_deleted.set_value(result.language or "auto")
        elapsed = time.time() - getattr(self, "transcribe_start_time", time.time())
        m, s = int(elapsed // 60), int(elapsed % 60)
        self.card_time.set_value(f"{m:02d}:{s:02d}")
        self.lbl_sum3.setText(t("completed.saved_as", name=os.path.basename(out_path)))
        self._switch_page(6)
        try:
            from application.services.history_store import HistoryStore

            with HistoryStore() as store:
                store.record_transcription_result(
                    result,
                    file_path=self.current_media_path,
                    file_format=output_format,
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Could not record the transcription (%s)", type(exc).__name__
            )
        self.transcribe_worker = None

    def _on_transcribe_failed(self, error_msg: str) -> None:
        logger.error("Transcription failed")
        modal = getattr(self, "transcribe_modal", None)
        if modal is not None and modal.isVisible():
            modal.reject()
        self._release_modal("transcribe_modal")
        if self.transcribe_cancelled or error_msg == t("transcribe.cancelled"):
            return
        ThemedMessageBox.critical(
            self,
            t("transcribe.error_title"),
            t("transcribe.error_generic"),
        )
        self.transcribe_worker = None

    def _build_pipeline_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        container = QWidget()
        container.setMaximumWidth(860)
        container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout = QVBoxLayout(container)
        layout.setContentsMargins(34, 26, 34, 30)
        layout.setSpacing(16)

        self.lbl_pipeline_title = QLabel(t("pipeline.title"))
        self.lbl_pipeline_title.setStyleSheet(
            f"font-family: 'Syne'; font-size: 26px; font-weight: 700; color: {Styles.TEXT};"
        )
        self.lbl_pipeline_sub = QLabel(t("pipeline.subtitle"))
        self.lbl_pipeline_sub.setStyleSheet(
            f"font-size: 13px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_pipeline_sub.setWordWrap(True)
        layout.addWidget(self.lbl_pipeline_title)
        layout.addWidget(self.lbl_pipeline_sub)

        stepper = QFrame()
        stepper.setObjectName("CardContainer")
        stepper_layout = QHBoxLayout(stepper)
        stepper_layout.setContentsMargins(18, 12, 18, 12)
        stepper_layout.setSpacing(8)
        step_keys = [
            "pipeline.step_transcribe",
            "pipeline.step_clean",
            "pipeline.step_analytics",
            "pipeline.step_qa",
            "pipeline.step_translate",
            "pipeline.step_export",
        ]
        self.pipeline_step_labels: list[QLabel] = []
        for position, key in enumerate(step_keys):
            dot = QLabel(str(position + 1))
            dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
            dot.setFixedSize(22, 22)
            dot.setStyleSheet(
                f"background: rgba(165, 212, 139, 0.14); color: {Styles.PRIMARY};"
                " border: 1px solid rgba(165, 212, 139, 0.45); border-radius: 11px;"
                " font-size: 11px; font-weight: 700;"
            )
            stepper_layout.addWidget(dot)
            step_label = QLabel(t(key))
            step_label.setStyleSheet(
                f"font-size: 12px; font-weight: 600; color: {Styles.TEXT};"
            )
            self.pipeline_step_labels.append(step_label)
            stepper_layout.addWidget(step_label)
            if position < len(step_keys) - 1:
                line = QFrame()
                line.setFixedHeight(1)
                line.setStyleSheet(f"background: {Styles.BORDER};")
                stepper_layout.addWidget(line, stretch=1)
        layout.addWidget(stepper)

        file_card = QFrame()
        file_card.setObjectName("CardContainer")
        f_layout = QHBoxLayout(file_card)
        f_layout.setContentsMargins(18, 14, 18, 14)
        self.lbl_pipeline_file = QLabel(t("pipeline.no_file"))
        self.lbl_pipeline_file.setStyleSheet(
            f"font-size: 13px; color: {Styles.TEXT_MUTED};"
        )
        f_layout.addWidget(self.lbl_pipeline_file, stretch=1)
        self.btn_choose_pipeline = QPushButton(t("pipeline.btn_choose"))
        self.btn_choose_pipeline.setProperty("class", "secondary-btn")
        self.btn_choose_pipeline.setIcon(
            Icons.get_icon(
                "folder",
                normal_color=Icons.DEFAULT_MUTED,
                active_color="#FFFFFF",
                size=16,
            )
        )
        self.btn_choose_pipeline.clicked.connect(self._choose_pipeline_file)
        f_layout.addWidget(self.btn_choose_pipeline)
        layout.addWidget(file_card)

        opts_card = QFrame()
        opts_card.setObjectName("CardContainer")
        o_layout = QGridLayout(opts_card)
        o_layout.setContentsMargins(18, 14, 18, 14)
        o_layout.setHorizontalSpacing(12)
        o_layout.setVerticalSpacing(10)
        self.lbl_pipeline_model = QLabel(t("pipeline.model"))
        self.cb_pipeline_model = QComboBox()
        self.cb_pipeline_model.addItems(
            ["tiny", "base", "small", "medium", "large-v3", "turbo"]
        )
        self.cb_pipeline_model.setCurrentText("small")
        self.lbl_pipeline_lang = QLabel(t("pipeline.language"))
        self.cb_pipeline_lang = QComboBox()
        self.cb_pipeline_lang.addItem(t("home.lang_auto"), "auto")
        for lang in self.translation_service.SUPPORTED_LANGUAGES:
            self.cb_pipeline_lang.addItem(lang["name"], lang["code"])
        self.lbl_pipeline_target = QLabel(t("pipeline.target"))
        self.cb_pipeline_target = QComboBox()
        for lang in self.translation_service.SUPPORTED_LANGUAGES:
            self.cb_pipeline_target.addItem(lang["name"], lang["code"])
        self.cb_pipeline_target.setCurrentIndex(self.cb_pipeline_target.findData("en"))
        self.lbl_pipeline_provider = QLabel(t("pipeline.provider"))
        self.cb_pipeline_provider = QComboBox()
        self.cb_pipeline_provider.addItems(
            ["google", "deepl", "openai", "ollama", "llm"]
        )
        self.lbl_pipeline_format = QLabel(t("pipeline.format"))
        self.cb_pipeline_format = QComboBox()
        self.cb_pipeline_format.addItems(["SRT (.srt)", "VTT (.vtt)"])
        o_layout.addWidget(self.lbl_pipeline_model, 0, 0)
        o_layout.addWidget(self.cb_pipeline_model, 0, 1)
        o_layout.addWidget(self.lbl_pipeline_lang, 0, 2)
        o_layout.addWidget(self.cb_pipeline_lang, 0, 3)
        o_layout.addWidget(self.lbl_pipeline_target, 1, 0)
        o_layout.addWidget(self.cb_pipeline_target, 1, 1)
        o_layout.addWidget(self.lbl_pipeline_provider, 1, 2)
        o_layout.addWidget(self.cb_pipeline_provider, 1, 3)
        o_layout.addWidget(self.lbl_pipeline_format, 2, 0)
        o_layout.addWidget(self.cb_pipeline_format, 2, 1)
        layout.addWidget(opts_card)

        stages_card = QFrame()
        stages_card.setObjectName("CardContainer")
        s_layout = QGridLayout(stages_card)
        s_layout.setContentsMargins(18, 14, 18, 14)
        s_layout.setHorizontalSpacing(12)
        s_layout.setVerticalSpacing(10)
        self.lbl_pipeline_clean = QLabel(t("pipeline.clean"))
        self.lbl_pipeline_clean_desc = QLabel(t("pipeline.clean_desc"))
        self.toggle_pipeline_clean = ModernToggle(checked=True)
        self.lbl_pipeline_translate = QLabel(t("pipeline.translate"))
        self.lbl_pipeline_translate_desc = QLabel(t("pipeline.translate_desc"))
        self.toggle_pipeline_translate = ModernToggle(checked=False)
        self.lbl_pipeline_qa = QLabel(t("pipeline.qa"))
        self.lbl_pipeline_qa_desc = QLabel(t("pipeline.qa_desc"))
        self.toggle_pipeline_qa = ModernToggle(checked=True)
        self.lbl_pipeline_strict = QLabel(t("pipeline.strict"))
        self.lbl_pipeline_strict_desc = QLabel(t("pipeline.strict_desc"))
        self.toggle_pipeline_strict = ModernToggle(checked=False)
        self.lbl_pipeline_burn = QLabel(t("pipeline.burn"))
        self.lbl_pipeline_burn_desc = QLabel(t("pipeline.burn_desc"))
        self.toggle_pipeline_burn = ModernToggle(checked=False)

        def stage_cell(name: QLabel, desc: QLabel, toggle: ModernToggle) -> QWidget:
            cell = QWidget()
            cell_layout = QHBoxLayout(cell)
            cell_layout.setContentsMargins(0, 0, 0, 0)
            cell_layout.setSpacing(10)
            texts = QVBoxLayout()
            texts.setSpacing(2)
            name.setStyleSheet(
                f"font-size: 13px; font-weight: 600; color: {Styles.TEXT};"
            )
            desc.setStyleSheet(f"font-size: 11px; color: {Styles.TEXT_MUTED};")
            desc.setWordWrap(True)
            texts.addWidget(name)
            texts.addWidget(desc)
            cell_layout.addLayout(texts, stretch=1)
            cell_layout.addWidget(toggle)
            return cell

        s_layout.addWidget(
            stage_cell(
                self.lbl_pipeline_clean,
                self.lbl_pipeline_clean_desc,
                self.toggle_pipeline_clean,
            ),
            0,
            0,
            1,
            2,
        )
        s_layout.addWidget(
            stage_cell(
                self.lbl_pipeline_translate,
                self.lbl_pipeline_translate_desc,
                self.toggle_pipeline_translate,
            ),
            0,
            2,
            1,
            2,
        )
        s_layout.addWidget(
            stage_cell(
                self.lbl_pipeline_qa,
                self.lbl_pipeline_qa_desc,
                self.toggle_pipeline_qa,
            ),
            1,
            0,
            1,
            2,
        )
        s_layout.addWidget(
            stage_cell(
                self.lbl_pipeline_strict,
                self.lbl_pipeline_strict_desc,
                self.toggle_pipeline_strict,
            ),
            1,
            2,
            1,
            2,
        )
        s_layout.addWidget(
            stage_cell(
                self.lbl_pipeline_burn,
                self.lbl_pipeline_burn_desc,
                self.toggle_pipeline_burn,
            ),
            2,
            0,
            1,
            2,
        )
        self.btn_choose_video_out = QPushButton(t("pipeline.btn_video_out"))
        self.btn_choose_video_out.setProperty("class", "secondary-btn")
        self.btn_choose_video_out.clicked.connect(self._choose_pipeline_video_out)
        s_layout.addWidget(self.btn_choose_video_out, 2, 2, 1, 2)
        layout.addWidget(stages_card)

        self.btn_start_pipeline = QPushButton(t("pipeline.btn_start"))
        self.btn_start_pipeline.setObjectName("PrimaryBtn")
        self.btn_start_pipeline.setIcon(
            Icons.get_icon(
                "zap", normal_color="#FFFFFF", active_color="#FFFFFF", size=16
            )
        )
        self.btn_start_pipeline.setMinimumHeight(46)
        self.btn_start_pipeline.clicked.connect(self._start_pipeline)
        layout.addWidget(self.btn_start_pipeline)

        layout.addStretch()
        page_layout.addWidget(container)
        return page

    def _choose_pipeline_file(self) -> None:
        chosen = ask_open_file(
            self,
            t("pipeline.choose_title", "Choose audio, video or subtitle"),
            self._pipeline_media_filter(),
        )
        if chosen:
            self.pipeline_input_path = chosen
            self.lbl_pipeline_file.setText(os.path.basename(chosen))

    def _pipeline_media_filter(self) -> str:
        from ..services.media_pipeline import MEDIA_EXTENSIONS, SUBTITLE_EXTENSIONS

        patterns = " ".join(
            f"*{ext}" for ext in sorted(MEDIA_EXTENSIONS | SUBTITLE_EXTENSIONS)
        )
        return (
            f"{t('pipeline.media_filter', patterns=patterns)};;{t('dialog.all_files')}"
        )

    def _choose_pipeline_video_out(self) -> None:
        chosen = ask_save_file(
            self,
            t("pipeline.video_out_title", "Output video"),
            f"{t('pipeline.video_out_filter')};;{t('dialog.all_files')}",
        )
        if chosen:
            self.pipeline_video_output = chosen

    def _start_pipeline(self) -> None:
        # D6: one pipeline at a time (same re-entrancy contract as the other
        # start handlers).
        worker = getattr(self, "pipeline_worker", None)
        if worker is not None and worker.isRunning():
            return
        if not self.pipeline_input_path or not os.path.exists(self.pipeline_input_path):
            ThemedMessageBox.warning(
                self,
                t("pipeline.file_req_title", "File missing"),
                t(
                    "pipeline.file_req_desc",
                    "Choose an audio, video or subtitle file.",
                ),
            )
            return
        do_translate = self.toggle_pipeline_translate.isChecked()
        target = self.cb_pipeline_target.currentData() or ""
        if do_translate and not target:
            ThemedMessageBox.warning(
                self,
                t("pipeline.target_req_title", "Target missing"),
                t(
                    "pipeline.target_req_desc",
                    "Specify the target language for translation.",
                ),
            )
            return
        do_burn = self.toggle_pipeline_burn.isChecked()
        if do_burn and not self.pipeline_video_output:
            ThemedMessageBox.warning(
                self,
                t("pipeline.video_req_title", "Output video missing"),
                t(
                    "pipeline.video_req_desc",
                    "Choose the output video file for burn-in.",
                ),
            )
            return
        output_format = "vtt" if self.cb_pipeline_format.currentIndex() == 1 else "srt"
        try:
            config = PipelineConfig(
                input_media=self.pipeline_input_path,
                transcription_model=self.cb_pipeline_model.currentText(),
                transcription_language=self.cb_pipeline_lang.currentData() or "auto",
                clean_enabled=self.toggle_pipeline_clean.isChecked(),
                qa_enabled=self.toggle_pipeline_qa.isChecked(),
                qa_strict=self.toggle_pipeline_strict.isChecked(),
                translation_enabled=do_translate,
                target_language=target,
                provider=self.cb_pipeline_provider.currentText(),
                output_format=output_format,
                burn_in_enabled=do_burn,
                output_video=self.pipeline_video_output,
            ).validate()
        except PipelineConfigError as exc:
            ThemedMessageBox.warning(
                self,
                t("pipeline.config_title"),
                str(exc),
            )
            return

        self.pipeline_cancelled = False
        self.pipeline_modal = ProgressModal(self)
        self.pipeline_modal.cancelled.connect(self._cancel_pipeline)
        self.pipeline_modal.show()

        self.pipeline_worker = PipelineWorker(config)
        self.pipeline_worker.step_updated.connect(self._on_pipeline_step)
        self.pipeline_worker.completed.connect(self._on_pipeline_completed)
        self.pipeline_worker.failed.connect(self._on_pipeline_failed)
        self.pipeline_worker.start()

    def _cancel_pipeline(self) -> None:
        self.pipeline_cancelled = True
        worker = getattr(self, "pipeline_worker", None)
        if worker is not None and worker.isRunning():
            worker.cancel()

    def _on_pipeline_step(self, stage_name: str, payload: object) -> None:
        from ..services.media_pipeline import STAGE_ORDER

        modal = getattr(self, "pipeline_modal", None)
        if modal is None or not modal.isVisible():
            return
        total = len(STAGE_ORDER)
        try:
            position = STAGE_ORDER.index(stage_name)
        except ValueError:
            return
        intra = 0.0
        text = stage_name
        if isinstance(payload, dict):
            state = payload.get("state")
            if state == "ok":
                intra = 1.0
                text = f"{stage_name} (ok)"
            elif state == "skipped":
                intra = 1.0
                text = f"{stage_name} (skipped)"
            else:
                ratio = payload.get("ratio")
                if isinstance(ratio, float):
                    intra = max(0.0, min(1.0, ratio))
                    text = f"{stage_name} ({int(intra * 100)}%)"
                elif isinstance(payload.get("segments"), int):
                    text = f"{stage_name} ({payload['segments']} cues)"
        overall = min(1.0, (position + intra) / total)
        modal.update_step(position % 6, done=(intra == 1.0), text_override=text)
        modal.set_progress(overall)

    def _on_pipeline_completed(self, result: PipelineResult) -> None:
        modal = getattr(self, "pipeline_modal", None)
        if modal is not None and modal.isVisible():
            modal.accept()
        self._release_modal("pipeline_modal")
        if self.pipeline_cancelled:
            return
        if not result.success:
            errors = "; ".join(
                f"[{e['stage']}] {e['error_type']}" for e in result.errors
            )
            ThemedMessageBox.critical(
                self,
                t("pipeline.error_title"),
                errors or t("pipeline.error_unknown"),
            )
            return
        self.saved_output_path = result.output_subtitle
        cues = (
            (result.analytics_after or {}).get("content", {}).get("subtitle_count", 0)
        )
        self.card_lines.set_value(str(cues))
        self.card_deleted.set_value(str(result.cleaning.get("lines_removed", 0)))
        qa_after = result.qa_after or {}
        timing_after = (result.analytics_after or {}).get("timing", {})
        self._set_completed_qa(
            int(qa_after.get("error_count", 0)),
            int(qa_after.get("warning_count", 0)),
            float(timing_after.get("max_cps", 0.0)),
            int(timing_after.get("overlapping_subtitles", 0)),
        )
        elapsed = result.total_duration_ms / 1000.0
        m, s = int(elapsed // 60), int(elapsed % 60)
        self.card_time.set_value(f"{m:02d}:{s:02d}")
        name = os.path.basename(result.output_subtitle or "")
        self.lbl_sum3.setText(t("completed.saved_as", name=name))
        self._switch_page(6)
        try:
            record_pipeline_result(
                result,
                self.pipeline_worker.config,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not record the pipeline (%s)", type(exc).__name__)

    def _on_pipeline_failed(self, error_msg: str) -> None:
        logger.error("Pipeline failed")
        modal = getattr(self, "pipeline_modal", None)
        if modal is not None and modal.isVisible():
            modal.reject()
        self._release_modal("pipeline_modal")
        if self.pipeline_cancelled or error_msg == t("pipeline.cancelled"):
            return
        ThemedMessageBox.critical(
            self,
            t("pipeline.error_title"),
            t("pipeline.error_desc", err=error_msg),
        )

    def _build_batch_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        container = QWidget()
        container.setMaximumWidth(16777215)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(34, 26, 34, 30)
        layout.setSpacing(16)

        self.lbl_batch_title = QLabel(t("batch.title"))
        self.lbl_batch_title.setStyleSheet(
            f"font-family: 'Syne'; font-size: 26px; font-weight: 700; color: {Styles.TEXT};"
        )
        self.lbl_batch_sub = QLabel(t("batch.subtitle"))
        self.lbl_batch_sub.setStyleSheet(
            f"font-size: 13px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_batch_sub.setWordWrap(True)
        layout.addWidget(self.lbl_batch_title)
        layout.addWidget(self.lbl_batch_sub)

        btn_layout = QHBoxLayout()
        self.btn_add_batch = QPushButton(t("batch.btn_add"))
        self.btn_add_batch.setProperty("class", "secondary-btn")
        self.btn_add_batch.setIcon(
            Icons.get_icon(
                "folder",
                normal_color=Icons.DEFAULT_MUTED,
                active_color="#FFFFFF",
                size=16,
            )
        )
        self.btn_add_batch.clicked.connect(self._add_batch_files)

        self.btn_clear_batch = QPushButton(t("batch.btn_clear"))
        self.btn_clear_batch.setProperty("class", "secondary-btn")
        self.btn_clear_batch.setIcon(
            Icons.get_icon(
                "close",
                normal_color=Icons.DEFAULT_MUTED,
                active_color="#FFFFFF",
                size=16,
            )
        )
        self.btn_clear_batch.clicked.connect(self._clear_batch_table)

        btn_layout.addWidget(self.btn_add_batch)
        btn_layout.addWidget(self.btn_clear_batch)
        btn_layout.addStretch()
        layout.addLayout(btn_layout)

        self.batch_table = QTableWidget()
        self.batch_table.setColumnCount(4)
        self.batch_table.setHorizontalHeaderLabels(
            [
                t("batch.col_file"),
                t("batch.col_size"),
                t("batch.col_format"),
                t("batch.col_status"),
            ]
        )
        batch_header = self.batch_table.horizontalHeader()
        if batch_header is not None:
            batch_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.batch_table.setMinimumHeight(240)
        layout.addWidget(self.batch_table)

        self.btn_start_batch = QPushButton(t("batch.btn_start"))
        self.btn_start_batch.setObjectName("PrimaryBtn")
        self.btn_start_batch.setIcon(
            Icons.get_icon(
                "zap", normal_color="#FFFFFF", active_color="#FFFFFF", size=16
            )
        )
        self.btn_start_batch.setMinimumHeight(46)
        self.btn_start_batch.clicked.connect(self._run_batch_processing)

        self.btn_cancel_batch = QPushButton(t("batch.btn_cancel"))
        self.btn_cancel_batch.setProperty("class", "secondary-btn")
        self.btn_cancel_batch.setMinimumHeight(46)
        self.btn_cancel_batch.setEnabled(False)
        self.btn_cancel_batch.clicked.connect(self.cancel_batch)

        batch_actions = QHBoxLayout()
        batch_actions.addWidget(self.btn_start_batch, stretch=1)
        batch_actions.addWidget(self.btn_cancel_batch)
        layout.addLayout(batch_actions)

        layout.addStretch()
        page_layout.addWidget(container)
        return page

    def _make_api_key_toggle(self, field: QLineEdit) -> QPushButton:
        """Create the show/hide toggle paired with an API key field."""
        button = QPushButton()
        button.setProperty("class", "secondary-btn")
        button.clicked.connect(
            lambda _checked=False, f=field, b=button: self._toggle_api_key_visibility(
                f, b
            )
        )
        self._sync_api_key_toggle(button, field)
        return button

    def _sync_api_key_toggle(self, button: QPushButton, field: QLineEdit) -> None:
        """Sync a toggle's icon and label with the field's echo mode."""
        is_hidden = field.echoMode() == QLineEdit.EchoMode.Password
        icon_name = "eye" if is_hidden else "eye_off"
        label = t("settings.show_api_key" if is_hidden else "settings.hide_api_key")
        button.setIcon(
            Icons.get_icon(
                icon_name,
                normal_color=Icons.DEFAULT_MUTED,
                active_color="#FFFFFF",
                size=16,
            )
        )
        button.setToolTip(label)
        button.setAccessibleName(label)

    def _toggle_api_key_visibility(self, field: QLineEdit, button: QPushButton) -> None:
        """Toggle an API key field between password and normal echo modes."""
        if field.echoMode() == QLineEdit.EchoMode.Password:
            field.setEchoMode(QLineEdit.EchoMode.Normal)
        else:
            field.setEchoMode(QLineEdit.EchoMode.Password)
        self._sync_api_key_toggle(button, field)

    def _refresh_api_key_toggles(self) -> None:
        """Re-sync API key toggles after a language change."""
        for field_name, button_name in (
            ("txt_deepl_key", "btn_toggle_deepl_key"),
            ("txt_openai_key", "btn_toggle_openai_key"),
        ):
            field = getattr(self, field_name, None)
            button = getattr(self, button_name, None)
            if field is not None and button is not None:
                self._sync_api_key_toggle(button, field)

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        container = QWidget()
        container.setMaximumWidth(860)
        container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout = QVBoxLayout(container)
        layout.setContentsMargins(34, 26, 34, 30)
        layout.setSpacing(18)

        self.lbl_settings_title = QLabel(t("settings.title"))
        self.lbl_settings_title.setStyleSheet(
            f"font-family: 'Syne'; font-size: 26px; font-weight: 700; color: {Styles.TEXT};"
        )
        layout.addWidget(self.lbl_settings_title)

        lang_card = QFrame()
        lang_card.setObjectName("CardContainer")
        l_layout = QVBoxLayout(lang_card)
        l_layout.setContentsMargins(18, 16, 18, 16)
        l_layout.setSpacing(10)

        self.lbl_appearance_title = QLabel(t("settings.appearance_title"))
        self.lbl_appearance_title.setStyleSheet(
            f"font-size: 15px; font-weight: 700; color: {Styles.TEXT};"
        )
        l_layout.addWidget(self.lbl_appearance_title)

        self.lbl_theme_label = QLabel(t("settings.theme_label"))
        self.lbl_theme_label.setStyleSheet(
            f"font-size: 13px; font-weight: 600; color: {Styles.TEXT};"
        )
        l_layout.addWidget(self.lbl_theme_label)
        theme_row = QHBoxLayout()
        theme_row.setSpacing(6)
        self.btn_theme_dark = QPushButton(t("settings.theme_dark"))
        self.btn_theme_light = QPushButton(t("settings.theme_light"))
        self.btn_theme_auto = QPushButton(t("settings.theme_auto"))
        self.bg_theme_seg = QButtonGroup()
        for mode, btn in (
            ("dark", self.btn_theme_dark),
            ("light", self.btn_theme_light),
            ("auto", self.btn_theme_auto),
        ):
            btn.setProperty("class", "seg-btn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.bg_theme_seg.addButton(btn)
            btn.clicked.connect(lambda _checked=False, m=mode: self._set_theme_mode(m))
            theme_row.addWidget(btn)
        theme_row.addStretch()
        self.btn_theme_dark.setChecked(True)
        l_layout.addLayout(theme_row)

        self.lbl_lang_card_title = QLabel(t("settings.lang_card_title"))
        self.lbl_lang_card_title.setStyleSheet(
            f"font-size: 13px; font-weight: 600; color: {Styles.TEXT};"
        )
        self.lbl_lang_card_desc = QLabel(t("settings.lang_card_desc"))
        self.lbl_lang_card_desc.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_lang_card_desc.setWordWrap(True)
        l_layout.addWidget(self.lbl_lang_card_title)
        l_layout.addWidget(self.lbl_lang_card_desc)

        self.cb_settings_lang = QComboBox()
        self.cb_settings_lang.addItem(t("settings.lang_auto"), "auto")
        for code, meta in self.i18n.SUPPORTED_LANGUAGES.items():
            self.cb_settings_lang.addItem(meta["native"], code)
        cfg_lang = self.i18n.get_configured_language()
        s_idx = self.cb_settings_lang.findData(cfg_lang)
        if s_idx >= 0:
            self.cb_settings_lang.setCurrentIndex(s_idx)
        self.cb_settings_lang.currentIndexChanged.connect(
            self._on_settings_lang_changed
        )
        l_layout.addWidget(self.cb_settings_lang)

        # Clarifies which language is effectively active when "Auto (System)" is selected.
        self.lbl_lang_effective = QLabel()
        self.lbl_lang_effective.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_lang_effective.setWordWrap(True)
        l_layout.addWidget(self.lbl_lang_effective)
        layout.addWidget(lang_card)

        deepl_card = QFrame()
        deepl_card.setObjectName("CardContainer")
        d_layout = QVBoxLayout(deepl_card)
        d_layout.setContentsMargins(18, 16, 18, 16)
        d_layout.setSpacing(10)

        self.lbl_deepl_title = QLabel(t("settings.deepl_title"))
        self.lbl_deepl_title.setStyleSheet(
            f"font-size: 15px; font-weight: 700; color: {Styles.TEXT};"
        )
        self.lbl_deepl_desc = QLabel(t("settings.deepl_desc"))
        self.lbl_deepl_desc.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_deepl_desc.setWordWrap(True)
        d_layout.addWidget(self.lbl_deepl_title)
        d_layout.addWidget(self.lbl_deepl_desc)

        self.txt_deepl_key = QLineEdit()
        self.txt_deepl_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.txt_deepl_key.setPlaceholderText(t("settings.deepl_placeholder"))
        self.btn_toggle_deepl_key = self._make_api_key_toggle(self.txt_deepl_key)
        deepl_key_layout = QHBoxLayout()
        deepl_key_layout.setSpacing(8)
        deepl_key_layout.addWidget(self.txt_deepl_key)
        deepl_key_layout.addWidget(self.btn_toggle_deepl_key)
        d_layout.addLayout(deepl_key_layout)

        type_layout = QHBoxLayout()
        type_layout.setSpacing(6)
        self.rb_deepl_free = QPushButton(t("settings.deepl_free"))
        self.rb_deepl_pro = QPushButton(t("settings.deepl_pro"))
        for rb in (self.rb_deepl_free, self.rb_deepl_pro):
            rb.setProperty("class", "seg-btn")
            rb.setCheckable(True)
            rb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rb_deepl_free.setChecked(True)
        self.bg_deepl = QButtonGroup()
        self.bg_deepl.addButton(self.rb_deepl_free)
        self.bg_deepl.addButton(self.rb_deepl_pro)
        type_layout.addWidget(self.rb_deepl_free)
        type_layout.addWidget(self.rb_deepl_pro)
        type_layout.addStretch()
        d_layout.addLayout(type_layout)

        layout.addWidget(deepl_card)

        openai_card = QFrame()
        openai_card.setObjectName("CardContainer")
        o_layout = QVBoxLayout(openai_card)
        o_layout.setContentsMargins(18, 16, 18, 16)
        o_layout.setSpacing(10)

        self.lbl_openai_title = QLabel(t("settings.openai_title"))
        self.lbl_openai_title.setStyleSheet(
            f"font-size: 15px; font-weight: 700; color: {Styles.TEXT};"
        )
        o_layout.addWidget(self.lbl_openai_title)

        self.txt_openai_key = QLineEdit()
        self.txt_openai_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.txt_openai_key.setPlaceholderText(t("settings.openai_key_placeholder"))
        self.btn_toggle_openai_key = self._make_api_key_toggle(self.txt_openai_key)
        openai_key_layout = QHBoxLayout()
        openai_key_layout.setSpacing(8)
        openai_key_layout.addWidget(self.txt_openai_key)
        openai_key_layout.addWidget(self.btn_toggle_openai_key)
        o_layout.addLayout(openai_key_layout)

        self.txt_openai_url = QLineEdit()
        self.txt_openai_url.setPlaceholderText(t("settings.openai_url_placeholder"))
        o_layout.addWidget(self.txt_openai_url)

        self.txt_openai_model = QLineEdit()
        self.txt_openai_model.setPlaceholderText(t("settings.openai_model_placeholder"))
        o_layout.addWidget(self.txt_openai_model)

        layout.addWidget(openai_card)

        self.btn_save_settings = QPushButton(t("settings.btn_save"))
        self.btn_save_settings.setObjectName("PrimaryBtn")
        self.btn_save_settings.setIcon(
            Icons.get_icon(
                "check", normal_color="#FFFFFF", active_color="#FFFFFF", size=16
            )
        )
        self.btn_save_settings.setMinimumHeight(46)
        self.btn_save_settings.clicked.connect(self._save_settings)
        layout.addWidget(self.btn_save_settings)

        layout.addStretch()
        page_layout.addWidget(container)
        return page

    def _build_completed_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        container = QWidget()
        container.setMaximumWidth(860)
        container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout = QVBoxLayout(container)
        layout.setContentsMargins(34, 26, 34, 30)
        layout.setSpacing(22)

        header_layout = QHBoxLayout()
        header_layout.setSpacing(14)
        check_icon = QLabel()
        check_icon.setPixmap(
            Icons.get_pixmap("check", color=Icons.DEFAULT_SUCCESS, size=34)
        )

        text_layout = QVBoxLayout()
        self.lbl_completed_title = QLabel(t("completed.title"))
        self.lbl_completed_title.setStyleSheet(
            f"font-family: 'Syne'; font-size: 26px; font-weight: 700; color: {Styles.TEXT};"
        )
        self.lbl_completed_sub = QLabel(t("completed.subtitle"))
        self.lbl_completed_sub.setStyleSheet(
            f"font-size: 13px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_completed_sub.setWordWrap(True)
        text_layout.addWidget(self.lbl_completed_title)
        text_layout.addWidget(self.lbl_completed_sub)

        header_layout.addWidget(check_icon)
        header_layout.addLayout(text_layout)
        header_layout.addStretch()
        layout.addLayout(header_layout)

        cards_layout = QHBoxLayout()
        cards_layout.setSpacing(14)
        self.card_lines = MetricCard("file", "0", t("completed.card_lines"))
        self.card_deleted = MetricCard("clean", "0", t("completed.card_deleted"))
        self.card_time = MetricCard("clock", "00:00", t("completed.card_time"))
        cards_layout.addWidget(self.card_lines)
        cards_layout.addWidget(self.card_deleted)
        cards_layout.addWidget(self.card_time)
        layout.addLayout(cards_layout)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(12)
        self.btn_open_file = QPushButton(t("completed.btn_open_file"))
        self.btn_open_file.setObjectName("PrimaryBtn")
        self.btn_open_file.setIcon(
            Icons.get_icon(
                "file", normal_color="#FFFFFF", active_color="#FFFFFF", size=16
            )
        )
        self.btn_open_file.clicked.connect(self._open_saved_file)

        self.btn_open_folder = QPushButton(t("completed.btn_open_folder"))
        self.btn_open_folder.setProperty("class", "secondary-btn")
        self.btn_open_folder.setIcon(
            Icons.get_icon(
                "folder",
                normal_color=Icons.DEFAULT_MUTED,
                active_color="#FFFFFF",
                size=16,
            )
        )
        self.btn_open_folder.clicked.connect(self._open_output_folder)

        self.btn_to_preview = QPushButton(t("completed.btn_to_preview"))
        self.btn_to_preview.setProperty("class", "secondary-btn")
        self.btn_to_preview.setIcon(
            Icons.get_icon(
                "translate",
                normal_color=Icons.DEFAULT_MUTED,
                active_color="#FFFFFF",
                size=16,
            )
        )
        self.btn_to_preview.clicked.connect(lambda: self._switch_page(1))

        btn_row.addWidget(self.btn_open_file)
        btn_row.addWidget(self.btn_open_folder)
        btn_row.addWidget(self.btn_to_preview)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        qa_card = QFrame()
        qa_card.setObjectName("CardContainer")
        qa_layout = QVBoxLayout(qa_card)
        qa_layout.setContentsMargins(20, 16, 20, 16)
        qa_layout.setSpacing(10)
        self.lbl_completed_qa_title = QLabel(t("completed.qa_title"))
        self.lbl_completed_qa_title.setStyleSheet(
            f"font-size: 15px; font-weight: 700; color: {Styles.TEXT};"
        )
        qa_layout.addWidget(self.lbl_completed_qa_title)
        qa_pills = QHBoxLayout()
        qa_pills.setSpacing(8)
        self.pill_qa_errors = QLabel()
        self.pill_qa_warnings = QLabel()
        self.pill_qa_cps = QLabel()
        self.pill_qa_overlaps = QLabel()
        for pill in (
            self.pill_qa_errors,
            self.pill_qa_warnings,
            self.pill_qa_cps,
            self.pill_qa_overlaps,
        ):
            pill.setProperty("class", "pill-neutral")
            qa_pills.addWidget(pill)
        qa_pills.addStretch()
        qa_layout.addLayout(qa_pills)
        layout.addWidget(qa_card)

        summary_card = QFrame()
        summary_card.setObjectName("CardContainer")
        s_layout = QVBoxLayout(summary_card)
        s_layout.setContentsMargins(20, 16, 20, 16)
        s_layout.setSpacing(8)

        self.lbl_summary_head = QLabel(t("completed.summary_title"))
        self.lbl_summary_head.setStyleSheet(
            f"font-size: 15px; font-weight: 700; color: {Styles.TEXT};"
        )
        s_layout.addWidget(self.lbl_summary_head)

        self.lbl_sum1 = QLabel(t("completed.sum1"))
        self.lbl_sum2 = QLabel(t("completed.sum2"))
        self.lbl_sum3 = QLabel(t("completed.sum3"))
        for lbl in [self.lbl_sum1, self.lbl_sum2, self.lbl_sum3]:
            lbl.setStyleSheet(
                f"font-size: 13px; color: {Styles.SUCCESS}; font-weight: 500;"
            )
            s_layout.addWidget(lbl)

        layout.addWidget(summary_card)
        layout.addStretch()
        page_layout.addWidget(container)
        return page

    def _on_file_selected(self, subtitle_path: str, video_path: str) -> None:
        # DropZone tracks its own video path; MainWindow only needs the subtitle.
        self.current_subtitle_path = subtitle_path
        # Keep all three drop zones showing the same file (critic M-03).
        for zone in (self.drop_zone, self.clean_drop_zone, self.convert_drop_zone):
            if zone.current_subtitle_path != subtitle_path:
                zone.show_file(subtitle_path, video_path or None)
        self.btn_fast_clean.setEnabled(True)
        self.lbl_clean_cta_hint.hide()
        self.btn_run_convert.setEnabled(True)
        self._refresh_convert_chrome()

        if video_path and os.path.exists(video_path):
            self.video_player.load_video(video_path)

    def _refresh_convert_chrome(self) -> None:
        path = self.current_subtitle_path
        target = str(self.cb_convert_format.currentData() or "srt")
        self.cb_convert_format.set_code_tag(f".{target}")
        # Highlight the selected format's matrix cell (critic M-01).
        dark = Styles.is_dark()
        for (ext_widget, desc_widget), frame, code in zip(
            self.convert_matrix_cards,
            self.convert_matrix_frames,
            ("srt", "vtt", "ass", "txt"),
            strict=True,
        ):
            if code == target:
                frame.set_spec_fn(lambda d: button_spec("affirmative", d, "normal"))
                ext_widget.setStyleSheet(
                    "font-family: 'JetBrains Mono', 'Consolas', monospace;"
                    f" font-size: 12px; font-weight: 700;"
                    f" color: {'#C4EEB2' if dark else '#153827'};"
                )
                desc_widget.setStyleSheet(
                    f"font-size: 11px; color: {'#C4EEB2' if dark else '#153827'};"
                )
            else:
                frame.set_spec_fn(container_spec)
                ext_widget.setStyleSheet(
                    "font-family: 'JetBrains Mono', 'Consolas', monospace;"
                    f" font-size: 12px; font-weight: 700; color: {Styles.TEXT};"
                )
                desc_widget.setStyleSheet(
                    f"font-size: 11px; color: {Styles.TEXT_MUTED};"
                )
            frame.update()
        if not path:
            self.lbl_convert_pill.hide()
            self.lbl_convert_output_note.setText("")
            return
        source = os.path.splitext(path)[1].lstrip(".").upper()
        self.lbl_convert_pill.setText(
            t("convert.pill_ready", source=source, target=target.upper())
        )
        self.lbl_convert_pill.show()
        base, _ = os.path.splitext(os.path.basename(path))
        self.lbl_convert_output_note.setText(
            t("convert.output_note", name=f"{base}_processed.{target}")
        )

    def _release_modal(self, attr: str) -> None:
        """Drop a finished flow's modal so it is freed, not just hidden.

        The terminal handlers accept/reject the dialog and then release it;
        progress handlers read the attribute through ``getattr`` so a
        released (None) modal is a no-op for late signals.
        """
        modal = getattr(self, attr, None)
        if modal is not None:
            setattr(self, attr, None)
            modal.deleteLater()

    def _start_processing(self) -> None:
        # D6: one process job at a time; a second start would overwrite
        # ``self.worker`` and race the stateful ``SubtitleService``. A1:
        # the file IO workers share the same service, so they block too.
        if self._heavy_worker_running():
            return
        if not self.current_subtitle_path or not os.path.exists(
            self.current_subtitle_path
        ):
            ThemedMessageBox.warning(
                self, t("alert.file_req_title"), t("alert.file_req_desc")
            )
            return

        self._persist_home_options()
        target_lang = self.cb_target_lang.currentData()
        source_lang = self.cb_source_lang.currentData()
        engine = self.cb_engine.currentData()
        do_translate = self.toggle_translate.isChecked()
        do_clean = self.toggle_clean.isChecked()
        parallel = self.toggle_parallel.isChecked()
        preserve_format = self.toggle_preserve.isChecked()
        target_format = None if preserve_format else "srt"

        self.modal = ProgressModal(self)
        self.modal.cancelled.connect(self._cancel_worker)
        self.modal.show()

        self.worker: Optional[ProcessWorker] = ProcessWorker(
            service=self.subtitle_service,
            file_path=self.current_subtitle_path,
            do_clean=do_clean,
            do_translate=do_translate,
            target_lang=target_lang,
            source_lang=source_lang,
            engine=engine,
            target_format=target_format,
            parallel=parallel,
        )
        self.worker.step_updated.connect(self._on_worker_step)
        self.worker.completed.connect(self._on_processing_completed)
        self.worker.failed.connect(self._on_processing_failed)
        self.worker.cancelled.connect(self._on_processing_cancelled)
        self.start_process_time = time.time()
        self.worker.start()

    def _heavy_worker_running(self) -> bool:
        # A1: the file IO workers share the stateful SubtitleService with
        # the processing worker, so no heavy job may overlap another.
        for attr in ("worker", "_io_worker"):
            worker = getattr(self, attr, None)
            if worker is not None and worker.isRunning():
                return True
        return False

    def _cancel_worker(self) -> None:
        worker = getattr(self, "worker", None)
        if worker is not None and worker.isRunning() and hasattr(worker, "cancel"):
            worker.cancel()

    def _on_worker_step(self, step_name: str, payload: object) -> None:
        modal = getattr(self, "modal", None)
        if modal is None or not modal.isVisible():
            return

        if step_name == "step_reading":
            modal.update_step(0, done=True)
            modal.set_progress(0.15)
        elif step_name == "step_analyzing":
            modal.update_step(1, done=True)
            modal.set_progress(0.30)
        elif step_name == "step_cleaning":
            modal.update_step(2, done=True)
            modal.set_progress(0.45)
        elif step_name == "step_translating" and isinstance(payload, tuple):
            completed, total = payload
            ratio = completed / max(1, total)
            modal.update_step(
                3,
                done=(completed == total),
                text_override=t(
                    "progress.translating_progress", done=completed, total=total
                ),
            )
            overall = 0.45 + (ratio * 0.45)
            elapsed = time.time() - self.start_process_time
            remaining = int((elapsed / max(0.01, ratio)) - elapsed) if ratio > 0 else 0
            modal.set_progress(overall, remaining_seconds=max(0, remaining))
        elif step_name == "step_formatting":
            modal.update_step(4, done=True)
            modal.set_progress(0.95)
        elif step_name == "step_saving":
            modal.update_step(5, done=True)
            modal.set_progress(1.0, 0)

    def _set_completed_qa(
        self, errors: int, warnings: int, max_cps: float, overlaps: int
    ) -> None:
        self._completed_qa = (errors, warnings, max_cps, overlaps)
        self.pill_qa_errors.setText(t("completed.qa_errors", count=errors))
        self.pill_qa_errors.setProperty("class", "pill-err" if errors else "pill-ok")
        self.pill_qa_warnings.setText(t("completed.qa_warnings", count=warnings))
        self.pill_qa_warnings.setProperty(
            "class", "pill-warn" if warnings else "pill-neutral"
        )
        self.pill_qa_cps.setText(t("completed.qa_max_cps", value=f"{max_cps:.1f}"))
        self.pill_qa_cps.setProperty("class", "pill-info")
        self.pill_qa_overlaps.setText(t("completed.qa_overlaps", count=overlaps))
        self.pill_qa_overlaps.setProperty(
            "class", "pill-warn" if overlaps else "pill-neutral"
        )
        for pill in (
            self.pill_qa_errors,
            self.pill_qa_warnings,
            self.pill_qa_cps,
            self.pill_qa_overlaps,
        ):
            pill_style = pill.style()
            if pill_style is not None:
                pill_style.unpolish(pill)
                pill_style.polish(pill)

    def _on_processing_completed(self, result: ProcessingResult) -> None:
        modal = getattr(self, "modal", None)
        if modal is not None and modal.isVisible():
            modal.accept()
        self._release_modal("modal")

        self.last_result = result
        base, ext = os.path.splitext(cast(str, self.current_subtitle_path))
        out_path = f"{base}_processed{ext}"
        try:
            # L9: atomic write, so a failure never destroys the previous good file.
            self.subtitle_service.write_output_file(out_path, result.output_content)
            self.saved_output_path = out_path
        except Exception:
            logger.exception("Could not save the processed result")
            ThemedMessageBox.critical(
                self,
                t("alert.save_error_title"),
                t("alert.save_error_desc", err="write error"),
            )
            return

        self.diff_viewer.load_subtitles(result.original_items, result.processed_items)
        self.video_player.set_subtitles(result.processed_items)

        self.card_lines.set_value(str(result.stats.total_lines))
        self.card_deleted.set_value(str(result.stats.deleted_lines))
        m = int(result.stats.elapsed_time // 60)
        s = int(result.stats.elapsed_time % 60)
        self.card_time.set_value(f"{m:02d}:{s:02d}")
        from application.services.subtitle_analytics import (
            SubtitleAnalyticsService,
        )

        analytics = SubtitleAnalyticsService().analyze(result.processed_items)
        self._set_completed_qa(
            analytics.quality.errors,
            analytics.quality.warnings,
            analytics.timing.max_cps,
            analytics.timing.overlapping_subtitles,
        )
        self.lbl_sum3.setText(t("completed.saved_as", name=os.path.basename(out_path)))

        self._switch_page(6)

        from application.services.history_store import record_result_safely

        worker = getattr(self, "worker", None)
        record_result_safely(
            result,
            operation="process",
            file_path=getattr(worker, "file_path", self.current_subtitle_path),
            file_format=getattr(worker, "target_format", None),
            source_language=getattr(worker, "source_lang", None),
            target_language=getattr(worker, "target_lang", None),
            engine=getattr(worker, "engine", None),
        )

        failures = result.stats.translation_failures
        if failures:
            logger.warning(
                "Incomplete translation: %s of %s blocks keep the original text",
                failures,
                len(result.processed_items),
            )
            ThemedMessageBox.warning(
                self,
                t("alert.translation_failures_title"),
                t(
                    "alert.translation_failures_desc",
                    failed=failures,
                    total=len(result.processed_items),
                ),
            )

        # P1: blocks the parser could not use are surfaced, never silently
        # dropped; the output is still delivered (advisory, not failure).
        parse_issues = list(getattr(result, "parse_issues", []) or [])
        if parse_issues:
            kinds = ", ".join(sorted({issue.kind for issue in parse_issues}))
            logger.warning(
                "The parser could not use %s block(s): %s",
                len(parse_issues),
                kinds,
            )
            ThemedMessageBox.warning(
                self,
                t("alert.parse_issues_title"),
                t(
                    "alert.parse_issues_desc",
                    count=len(parse_issues),
                    kinds=kinds,
                ),
            )
        self.worker = None

    def _on_processing_failed(self, error_msg: str) -> None:
        logger.error("Processing failed")
        modal = getattr(self, "modal", None)
        if modal is not None and modal.isVisible():
            modal.reject()
        self._release_modal("modal")
        ThemedMessageBox.critical(
            self,
            t("alert.process_error_title"),
            t("alert.process_error_desc", err="internal error"),
        )
        self.worker = None

    def _on_processing_cancelled(self) -> None:
        """The user cancelled: close the modal, publish nothing."""
        logger.info("Processing cancelled by the user")
        modal = getattr(self, "modal", None)
        if modal is not None and modal.isVisible():
            modal.reject()
        self._release_modal("modal")
        self.worker = None

    def _start_fast_clean(self) -> None:
        # D6: same re-entrancy guard as _start_processing (shared worker
        # attribute and shared service instance).
        if self._heavy_worker_running():
            return
        if not self.current_subtitle_path or not os.path.exists(
            self.current_subtitle_path
        ):
            ThemedMessageBox.warning(
                self, t("alert.file_req_title"), t("alert.file_req_desc")
            )
            return

        # Same feedback as the main flow: progress modal, step updates
        # and cancellation — a heavy clean must not run invisibly.
        self.modal = ProgressModal(self)
        self.modal.cancelled.connect(self._cancel_worker)
        self.modal.show()

        # Cleaning never translates: ``ProcessWorker`` defaults apply, so no
        # inert language/engine arguments are passed.
        self.worker = ProcessWorker(
            service=self.subtitle_service,
            file_path=self.current_subtitle_path,
            do_clean=True,
        )
        self.worker.step_updated.connect(self._on_worker_step)
        self.worker.completed.connect(self._on_processing_completed)
        self.worker.failed.connect(self._on_processing_failed)
        self.worker.cancelled.connect(self._on_processing_cancelled)
        self.start_process_time = time.time()
        self.worker.start()

    def _run_format_conversion(self) -> None:
        if not self.current_subtitle_path or not os.path.exists(
            self.current_subtitle_path
        ):
            ThemedMessageBox.warning(
                self, t("alert.file_req_title"), t("alert.file_req_convert_desc")
            )
            return
        if self._heavy_worker_running():
            return

        tgt_fmt = str(self.cb_convert_format.currentData() or "srt")

        base, _ = os.path.splitext(self.current_subtitle_path)
        out_path = f"{base}_processed.{tgt_fmt}"

        self._io_worker: Union[FormatConversionWorker, SubtitleLoadWorker] = (
            FormatConversionWorker(
                service=self.subtitle_service,
                file_path=self.current_subtitle_path,
                target_format=tgt_fmt,
                out_path=out_path,
            )
        )
        self._io_worker.completed.connect(self._on_conversion_completed)
        self._io_worker.failed.connect(self._on_conversion_failed)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self._io_worker.start()

    def _on_conversion_completed(self, out_path: str) -> None:
        QApplication.restoreOverrideCursor()
        self.saved_output_path = out_path
        ThemedMessageBox.information(
            self,
            t("alert.conv_success_title"),
            t("alert.conv_success_desc", path=out_path),
        )

    def _on_conversion_failed(self, exc: Exception) -> None:
        QApplication.restoreOverrideCursor()
        if isinstance(exc, SubtitleFileTooLargeError):
            self._show_file_too_large(exc)
            return
        ThemedMessageBox.critical(
            self,
            t("alert.conv_error_title"),
            t("alert.conv_error_desc", err="conversion error"),
        )

    def _show_file_too_large(self, exc: SubtitleFileTooLargeError) -> None:
        ThemedMessageBox.critical(
            self,
            t("alert.file_too_large_title"),
            t(
                "alert.file_too_large_desc",
                size=f"{exc.size_bytes / (1024 * 1024):.1f}",
                limit=str(exc.limit_bytes // (1024 * 1024)),
            ),
        )

    def _on_subtitles_edited(self, edited_items: List[SubtitleItem]) -> None:
        if self.last_result:
            self.last_result.processed_items = edited_items
        self.video_player.set_subtitles(edited_items)

    def _on_preview_search_changed(self, text: str) -> None:
        """Publish the match counter now and defer the visibility pass."""
        self._pending_search = text
        self._on_preview_count_changed(*self.diff_viewer.count_matches(text))
        self._search_timer.start()

    def _apply_preview_filter(self) -> None:
        """Apply the pending search once the user stops typing."""
        self.diff_viewer.filter_subtitles(self._pending_search)

    def _on_preview_count_changed(self, visible: int, total: int) -> None:
        if hasattr(self, "lbl_studio_pill"):
            translated = sum(
                1 for item in self.diff_viewer.processed_items if item.text.strip()
            )
            self.lbl_studio_pill.setText(
                t("preview.pill_counts", cues=total, translated=translated)
            )
            self.lbl_studio_pill.setVisible(total > 0)
        if total == 0:
            self.lbl_preview_sub_counter.setText(t("preview.sub_count_zero"))
        elif visible == total:
            self.lbl_preview_sub_counter.setText(
                t("preview.sub_count_all", total=total)
            )
        else:
            self.lbl_preview_sub_counter.setText(
                t("preview.sub_count_filtered", visible=visible, total=total)
            )

    def _on_video_position_sync(self, pos_ms: int) -> None:
        self.diff_viewer.highlight_cue_at_ms(
            pos_ms, auto_scroll=self.tgl_autoscroll.isChecked()
        )

    def _export_result_file(self) -> None:
        items = self.diff_viewer.get_processed_subtitles()
        if not items and self.last_result:
            items = self.last_result.processed_items

        if not items:
            ThemedMessageBox.information(
                self, t("alert.info_title"), t("alert.nothing_save_desc")
            )
            return

        suggested_name = "subtitulo_editado.srt"
        if self.saved_output_path:
            suggested_name = self.saved_output_path
        elif self.current_subtitle_path:
            base, ext = os.path.splitext(cast(str, self.current_subtitle_path))
            suggested_name = f"{base}_editado{ext}"

        path = ask_save_file(
            self,
            t("preview.save_dialog_title"),
            t("preview.save_filter"),
            suggested_name,
        )
        if path:
            ext = os.path.splitext(path)[1].lstrip(".")
            try:
                content = self.subtitle_service.format_output(items, ext)
                self.subtitle_service.write_output_file(path, content)
            except Exception:
                # Same safety net as the processing save: a failed export
                # is reported, never an unhandled traceback.
                logger.exception("Could not export the edited subtitles")
                ThemedMessageBox.critical(
                    self,
                    t("alert.save_error_title"),
                    t("alert.save_error_desc", err="write error"),
                )
                return
            self.saved_output_path = path
            ThemedMessageBox.information(
                self,
                t("alert.save_success_title"),
                t("alert.save_success_desc", path=path),
            )

    def _open_burn_in_dialog(self) -> None:
        items = self.diff_viewer.get_processed_subtitles()
        if not items and self.last_result:
            items = self.last_result.processed_items

        if not items:
            ThemedMessageBox.information(
                self, t("alert.no_subs_title"), t("alert.no_subs_desc")
            )
            return

        video_path = ""
        if self.video_player.player is not None:
            source = self.video_player.player.source()
            if source and source.isValid() and not source.isEmpty():
                video_path = source.toLocalFile()
        if not video_path and self.current_subtitle_path:
            matching = self.drop_zone._find_matching_video(self.current_subtitle_path)
            if matching:
                video_path = matching

        if not video_path:
            path = ask_open_file(
                self, t("burn.select_video_title"), t("preview.video_filter")
            )
            if not path:
                return
            video_path = path
            self.video_player.load_video(path)

        dialog = BurnInDialog(video_path=video_path, subtitle_items=items, parent=self)
        dialog.burn_requested.connect(self._start_burn_in_process)
        dialog.exec()
        dialog.deleteLater()

    def _start_burn_in_process(
        self, v_path: str, o_path: str, items: list, opts: BurnInOptions
    ) -> None:
        modal = BurnInProgressModal(v_path, o_path, items, opts, parent=self)
        self.burn_modal = modal
        self.burn_worker = getattr(modal, "worker", None)
        try:
            modal.exec()
        finally:
            # The modal cannot close while its worker runs, so exec()
            # returns only once the worker is finished and releasable.
            self.burn_modal = None
            self.burn_worker = None
            modal.deleteLater()

    def _browse_preview_file(self) -> None:
        path = ask_open_file(
            self, t("preview.select_subtitle_title"), t("preview.sub_filter")
        )
        if not path:
            return
        if self._heavy_worker_running():
            return
        # Route through the shared entry so Clean/Convert enable too (H-01).
        self._on_file_selected(path, "")
        fmt = self.subtitle_service.detect_format("", path)
        self._io_worker = SubtitleLoadWorker(self.subtitle_service, path, fmt)
        self._io_worker.completed.connect(self._on_preview_loaded)
        self._io_worker.failed.connect(self._on_preview_load_failed)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self._io_worker.start()

    def _on_preview_loaded(
        self, payload: Tuple[str, List[SubtitleItem], List[SubtitleItem]]
    ) -> None:
        QApplication.restoreOverrideCursor()
        path, items, edited_items = payload
        self.diff_viewer.load_subtitles(items, edited_items)
        self.video_player.set_subtitles(edited_items)
        matching_vid = self.drop_zone._find_matching_video(path)
        if matching_vid:
            self.video_player.load_video(matching_vid)

    def _on_preview_load_failed(self, exc: Exception) -> None:
        QApplication.restoreOverrideCursor()
        if isinstance(exc, SubtitleFileTooLargeError):
            self._show_file_too_large(exc)
            return
        ThemedMessageBox.critical(
            self,
            t("alert.load_error_title"),
            t("alert.load_error_desc", err="unreadable file"),
        )

    def _open_saved_file(self) -> None:
        if self.saved_output_path and os.path.exists(self.saved_output_path):
            open_path(self.saved_output_path)

    def _open_output_folder(self) -> None:
        if self.saved_output_path and os.path.exists(self.saved_output_path):
            reveal_path(self.saved_output_path)

    def _add_batch_files(self) -> None:
        files = ask_open_files(self, t("batch.title"), t("preview.sub_filter"))
        for f in files:
            row = self.batch_table.rowCount()
            self.batch_table.insertRow(row)
            self.batch_table.setItem(row, 0, QTableWidgetItem(f))
            size = (
                f"{os.path.getsize(f) / 1024:.1f} KB" if os.path.exists(f) else "0 KB"
            )
            self.batch_table.setItem(row, 1, QTableWidgetItem(size))
            ext = os.path.splitext(f)[1].upper().lstrip(".")
            self.batch_table.setItem(row, 2, QTableWidgetItem(ext))
            self._set_cell_pill(
                self.batch_table, row, 3, t("batch.status_queued"), "pill-neutral"
            )

    def _clear_batch_table(self) -> None:
        self.batch_table.setRowCount(0)

    def cancel_batch(self) -> None:
        """Cooperatively stop any in-flight batch processing."""
        self._batch_cancelled = True
        if hasattr(self, "_batch_cancel_event"):
            self._batch_cancel_event.set()

    def _run_batch_processing(self) -> None:
        """Start batch processing on a worker thread (A-4).

        The worker owns the loop; the UI thread only reacts to its signals, so
        the window stays responsive and the shared service cannot be re-entered
        through an event pump while a file is being processed.
        """
        if getattr(self, "_batch_running", False):
            return

        # A leftover cancel flag must not eat this click: it only steers
        # a batch that is actually running, via its cancel event.
        self._batch_cancelled = False
        if hasattr(self, "_batch_cancel_event"):
            self._batch_cancel_event.clear()

        rows = self.batch_table.rowCount()
        if rows == 0:
            ThemedMessageBox.information(
                self, t("alert.batch_empty_title"), t("alert.batch_empty_desc")
            )
            return

        files = []
        for row in range(rows):
            item = self.batch_table.item(row, 0)
            files.append(item.text().strip() if item else "")

        self._batch_running = True
        self._batch_files = files
        self._batch_cancel_event.clear()
        worker = BatchWorker(
            self.subtitle_service,
            files,
            do_clean=self.toggle_clean.isChecked(),
            do_translate=self.toggle_translate.isChecked(),
            target_lang=self.cb_target_lang.currentData(),
            source_lang=self.cb_source_lang.currentData(),
            engine=self.cb_engine.currentData(),
            parallel=self.toggle_parallel.isChecked(),
            cancel_event=self._batch_cancel_event,
        )
        worker.row_started.connect(self._on_batch_row_started)
        worker.row_finished.connect(self._on_batch_row_finished)
        worker.completed.connect(self._on_batch_completed)
        self.batch_worker = worker
        self.btn_start_batch.setEnabled(False)
        self.btn_cancel_batch.setEnabled(True)
        worker.start()

    def _on_batch_row_started(self, row: int) -> None:
        if 0 <= row < self.batch_table.rowCount():
            self._set_cell_pill(
                self.batch_table,
                row,
                3,
                t("batch.status_processing"),
                "pill-info",
            )

    def _on_batch_row_finished(
        self, row: int, result: Optional[ProcessingResult], error: Optional[str]
    ) -> None:
        if not 0 <= row < self.batch_table.rowCount():
            return
        if result is None:
            self._set_cell_pill(
                self.batch_table,
                row,
                3,
                t("batch.status_error", err=error or "error"),
                "pill-err",
            )
            return
        self._set_cell_pill(
            self.batch_table, row, 3, t("batch.status_completed"), "pill-ok"
        )
        if row < len(self._batch_files):
            from application.services.history_store import record_result_safely

            record_result_safely(
                result,
                operation="process",
                file_path=self._batch_files[row],
                source_language=self.cb_source_lang.currentData(),
                target_language=self.cb_target_lang.currentData(),
                engine=self.cb_engine.currentData(),
            )

    def _on_batch_completed(self, cancelled: bool) -> None:
        self._batch_running = False
        self._batch_cancelled = False
        self._batch_cancel_event.clear()
        self.batch_worker = None
        self.btn_start_batch.setEnabled(True)
        self.btn_cancel_batch.setEnabled(False)
        if not cancelled:
            ThemedMessageBox.information(
                self, t("alert.batch_done_title"), t("alert.batch_done_desc")
            )

    def _load_config_values(self) -> None:
        self.txt_deepl_key.setText(self.config_service.get("deepl_api_key", ""))
        is_pro = self.config_service.get("deepl_type", "free") == "pro"
        self.rb_deepl_pro.setChecked(is_pro)
        self.rb_deepl_free.setChecked(not is_pro)

        self.txt_openai_key.setText(self.config_service.get("openai_api_key", ""))
        self.txt_openai_url.setText(
            self.config_service.get("openai_base_url", "https://api.openai.com/v1")
        )
        self.txt_openai_model.setText(
            self.config_service.get("openai_model", "gpt-4o-mini")
        )

        self._select_combo_data(
            self.cb_source_lang, self.config_service.get("source_lang", "auto")
        )
        self._select_combo_data(
            self.cb_target_lang, self.config_service.get("target_lang", "es")
        )
        self._select_combo_data(
            self.cb_engine, self.config_service.get("preferred_engine", "google")
        )
        self.toggle_clean.setChecked(bool(self.config_service.get("auto_clean", True)))
        self.toggle_preserve.setChecked(
            bool(self.config_service.get("preserve_format", True))
        )

    @staticmethod
    def _select_combo_data(combo: QComboBox, value: object) -> None:
        """Select the QComboBox item whose item data matches `value`, if found."""
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _persist_home_options(self) -> None:
        """Persist home page configuration options selected by the user to disk."""
        saved = [
            self.config_service.set("source_lang", self.cb_source_lang.currentData()),
            self.config_service.set("target_lang", self.cb_target_lang.currentData()),
            self.config_service.set("preferred_engine", self.cb_engine.currentData()),
            self.config_service.set("auto_clean", self.toggle_clean.isChecked()),
            self.config_service.set(
                "preserve_format", self.toggle_preserve.isChecked()
            ),
        ]
        if not all(saved):
            # Do not interrupt processing on settings save failure; log warning only.
            logger.warning(
                "Could not save the home page options (%s)",
                self.config_service.save_error,
            )

    def _save_settings(self) -> None:
        saved = [
            self.config_service.set("deepl_api_key", self.txt_deepl_key.text().strip()),
            self.config_service.set(
                "deepl_type", "pro" if self.rb_deepl_pro.isChecked() else "free"
            ),
            self.config_service.set(
                "openai_api_key", self.txt_openai_key.text().strip()
            ),
            self.config_service.set(
                "openai_base_url", self.txt_openai_url.text().strip()
            ),
            self.config_service.set(
                "openai_model", self.txt_openai_model.text().strip()
            ),
        ]
        if not all(saved):
            logger.error(
                "Could not save the settings (%s)",
                self.config_service.save_error,
            )
            ThemedMessageBox.warning(
                self,
                t("alert.settings_save_error_title"),
                t(
                    "alert.settings_save_error_desc",
                    path=self.config_service.config_file,
                ),
            )
            return
        ThemedMessageBox.information(
            self, t("settings.save_success_title"), t("settings.save_success")
        )

    def _btn_link_style(self) -> str:
        return """
            QPushButton {
                background: #1E293B;
                border: 1px solid #334155;
                border-radius: 6px;
                color: #F8FAFC;
                padding: 7px 14px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover {
                background: #334155;
                border-color: #85D7AE;
                color: #FFFFFF;
            }
        """

    def _license_file_candidates(self) -> List[str]:
        """Candidate paths where LICENSE may be located (repo, PyInstaller bundle, cwd)."""
        repo_root = os.path.dirname(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        )
        candidates = [
            os.path.join(repo_root, "LICENSE"),
            os.path.join(os.getcwd(), "LICENSE"),
        ]
        bundle_root = getattr(sys, "_MEIPASS", None)
        if bundle_root:
            candidates.insert(0, os.path.join(bundle_root, "LICENSE"))
        if getattr(sys, "frozen", False):
            candidates.insert(
                0, os.path.join(os.path.dirname(sys.executable), "LICENSE")
            )
        return candidates

    def _open_license_file(self) -> None:
        for lic_path in self._license_file_candidates():
            if os.path.exists(lic_path):
                open_path(lic_path)
                return
        QDesktopServices.openUrl(QUrl("https://www.gnu.org/licenses/gpl-3.0.html"))

    def _build_history_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(34, 26, 34, 30)
        page_layout.setSpacing(10)

        self.lbl_history_title = QLabel(t("history.title"))
        self.lbl_history_title.setStyleSheet(
            f"font-family: 'Syne'; font-size: 26px; font-weight: 700; color: {Styles.TEXT};"
        )
        self.lbl_history_title.setWordWrap(True)
        self.lbl_history_sub = QLabel(t("history.subtitle"))
        self.lbl_history_sub.setStyleSheet(
            f"font-size: 13px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_history_sub.setWordWrap(True)
        page_layout.addWidget(self.lbl_history_title)
        page_layout.addWidget(self.lbl_history_sub)

        self.btn_history_refresh = QPushButton(t("history.refresh"))
        self.btn_history_refresh.setProperty("class", "secondary-btn")
        self.btn_history_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_history_refresh.clicked.connect(self._refresh_history)
        page_layout.addWidget(
            self.btn_history_refresh, alignment=Qt.AlignmentFlag.AlignLeft
        )

        self.history_table = QTableWidget()
        self.history_table.setColumnCount(8)
        self.history_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        history_header = self.history_table.horizontalHeader()
        if history_header is not None:
            history_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.history_table.setColumnWidth(0, 150)
        history_vheader = self.history_table.verticalHeader()
        if history_vheader is not None:
            history_vheader.setVisible(False)
        page_layout.addWidget(self.history_table, stretch=1)

        self.lbl_history_empty = QLabel(t("history.empty"))
        self.lbl_history_empty.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_history_empty.setWordWrap(True)
        page_layout.addWidget(self.lbl_history_empty)
        self._refresh_history()
        return page

    def _set_cell_pill(
        self, table: QTableWidget, row: int, column: int, text: str, kind: str
    ) -> None:
        # A replaced cell widget is not deleted by setCellWidget and would
        # linger at its old geometry; remove it explicitly first.
        old = table.cellWidget(row, column)
        if old is not None:
            table.removeCellWidget(row, column)
            old.deleteLater()
        table.setCellWidget(row, column, self._make_pill(text, kind))

    @staticmethod
    def _make_pill(text: str, kind: str) -> QWidget:
        holder = QWidget()
        holder_layout = QHBoxLayout(holder)
        holder_layout.setContentsMargins(6, 3, 6, 3)
        holder_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        label = QLabel(text)
        label.setProperty("class", kind)
        holder_layout.addWidget(label)
        return holder

    def _refresh_history(self) -> None:
        from application.services.history_store import HistoryError, HistoryStore

        headers = [
            t("history.col_time"),
            t("history.col_file"),
            t("history.col_operation"),
            t("history.col_provider"),
            t("history.col_duration"),
            t("history.col_status"),
            t("history.col_fallback"),
            t("history.col_parse_issues"),
        ]
        self.history_table.setHorizontalHeaderLabels(headers)
        try:
            with HistoryStore() as store:
                rows = store.recent_runs(limit=100)
        except HistoryError:
            rows = []
            logger.warning("History is not available on the History page")
        self.history_table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            timestamp = str(row.get("timestamp") or "")[:19].replace("T", " ")
            file_path = str(row.get("file_path") or row.get("benchmark_id") or "")
            duration = row.get("duration_ms")
            self.history_table.setItem(index, 0, QTableWidgetItem(timestamp))
            self.history_table.setItem(
                index, 1, QTableWidgetItem(os.path.basename(file_path) or file_path)
            )
            self.history_table.setItem(
                index, 2, QTableWidgetItem(str(row.get("operation") or ""))
            )
            self.history_table.setItem(
                index,
                3,
                QTableWidgetItem(
                    str(row.get("requested_provider") or row.get("provider") or "")
                ),
            )
            if duration is None:
                duration_text = ""
            elif duration >= 1000:
                duration_text = f"{duration / 1000:.1f} s"
            else:
                duration_text = f"{duration} ms"
            self.history_table.setItem(index, 4, QTableWidgetItem(duration_text))
            status_text = (
                "ok" if row.get("success") else str(row.get("error_type") or "error")
            )
            self._set_cell_pill(
                self.history_table,
                index,
                5,
                status_text,
                "pill-ok" if row.get("success") else "pill-err",
            )
            if row.get("fallback_used"):
                self._set_cell_pill(
                    self.history_table, index, 6, "fallback", "pill-warn"
                )
            else:
                old_pill = self.history_table.cellWidget(index, 6)
                if old_pill is not None:
                    self.history_table.removeCellWidget(index, 6)
                    old_pill.deleteLater()
            # P1: parsed-but-unusable block count is visible, not discarded.
            parse_issues = row.get("parse_issues")
            self.history_table.setItem(
                index,
                7,
                QTableWidgetItem(str(parse_issues) if parse_issues else ""),
            )
        self.lbl_history_empty.setVisible(not rows)

    def _build_about_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("background: transparent; border: none;")

        container = QWidget()
        container.setMaximumWidth(860)
        container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout = QVBoxLayout(container)
        layout.setContentsMargins(34, 26, 34, 30)
        layout.setSpacing(20)

        header_card = QFrame()
        header_card.setObjectName("CardContainer")
        h_layout = QHBoxLayout(header_card)
        h_layout.setContentsMargins(24, 20, 24, 20)
        h_layout.setSpacing(20)

        logo = LogoBadge()
        logo.setFixedSize(56, 56)
        h_layout.addWidget(logo)

        h_info = QVBoxLayout()
        h_info.setSpacing(6)
        self.lbl_about_title = QLabel(t("about.title"))
        self.lbl_about_title.setStyleSheet(
            f"font-family: 'Syne'; font-size: 26px; font-weight: 700; color: {Styles.TEXT};"
        )
        app_title = self.lbl_about_title

        tag_row = QHBoxLayout()
        tag_row.setSpacing(8)
        self.lbl_version_badge = QLabel(t("about.version_pill"))
        v_badge = self.lbl_version_badge
        v_badge.setStyleSheet(f"""
            background: #295017;
            color: {Styles.ACCENT_LIGHT};
            font-size: 11px;
            font-weight: 700;
            padding: 3px 8px;
            border-radius: 4px;
            border: 1px solid #35591F;
        """)
        v_status = QLabel(t("about.status"))
        v_status.setStyleSheet(f"font-size: 12px; color: {Styles.TEXT_MUTED};")
        self.lbl_about_status = v_status
        tag_row.addWidget(v_badge)
        tag_row.addWidget(v_status)
        tag_row.addStretch()

        app_desc = QLabel(t("about.desc"))
        app_desc.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_SUBTLE}; line-height: 1.4;"
        )
        app_desc.setWordWrap(True)
        self.lbl_about_desc = app_desc

        h_info.addWidget(app_title)
        h_info.addLayout(tag_row)
        h_info.addWidget(app_desc)
        h_layout.addLayout(h_info, stretch=1)

        layout.addWidget(header_card)

        dev_card = QFrame()
        dev_card.setObjectName("CardContainer")
        d_layout = QVBoxLayout(dev_card)
        d_layout.setContentsMargins(24, 20, 24, 20)
        d_layout.setSpacing(12)

        dev_title = QLabel(t("about.author_title"))
        dev_title.setStyleSheet(
            f"font-size: 16px; font-weight: 700; color: {Styles.TEXT};"
        )
        self.lbl_dev_title = dev_title
        d_layout.addWidget(dev_title)

        dev_name = QLabel(APP_AUTHOR_NAME)
        dev_name.setStyleSheet(
            f"font-size: 18px; font-weight: 800; color: {Styles.PRIMARY};"
        )
        d_layout.addWidget(dev_name)

        self.lbl_dev_role = QLabel(
            f"{t('about.author_role')} · {t('about.author_location')}"
        )
        self.lbl_dev_role.setStyleSheet(
            f"font-size: 12px; color: {Styles.PRIMARY}; font-weight: 600;"
        )
        d_layout.addWidget(self.lbl_dev_role)

        self.lbl_dev_bio = QLabel(t("about.author_bio"))
        self.lbl_dev_bio.setStyleSheet(
            f"font-size: 13px; color: {Styles.TEXT_MUTED}; line-height: 1.4;"
        )
        self.lbl_dev_bio.setWordWrap(True)
        d_layout.addWidget(self.lbl_dev_bio)

        links_row = QHBoxLayout()
        links_row.setSpacing(12)

        btn_github = QPushButton(t("about.btn_profile") + f" (@{APP_GITHUB_OWNER})")
        btn_github.setStyleSheet(self._btn_link_style())
        btn_github.setIcon(
            Icons.get_icon(
                "external_link",
                normal_color=Icons.DEFAULT_MUTED,
                active_color="#FFFFFF",
                size=14,
            )
        )
        btn_github.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_github.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(APP_GITHUB_PROFILE_URL))
        )
        self.btn_github = btn_github
        links_row.addWidget(btn_github)

        btn_repo = QPushButton(t("about.btn_repo") + " (SRT4U)")
        btn_repo.setStyleSheet(self._btn_link_style())
        btn_repo.setIcon(
            Icons.get_icon(
                "external_link",
                normal_color=Icons.DEFAULT_MUTED,
                active_color="#FFFFFF",
                size=14,
            )
        )
        btn_repo.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_repo.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(APP_GITHUB_REPO_URL))
        )
        self.btn_repo = btn_repo
        links_row.addWidget(btn_repo)

        links_row.addStretch()
        d_layout.addLayout(links_row)

        layout.addWidget(dev_card)

        lic_card = QFrame()
        lic_card.setObjectName("CardContainer")
        l_layout = QVBoxLayout(lic_card)
        l_layout.setContentsMargins(24, 20, 24, 20)
        l_layout.setSpacing(12)

        lic_title = QLabel(t("about.license_title"))
        lic_title.setStyleSheet(
            f"font-size: 16px; font-weight: 700; color: {Styles.TEXT};"
        )
        self.lbl_lic_title = lic_title
        l_layout.addWidget(lic_title)

        lic_badge_row = QHBoxLayout()
        lic_badge_row.setSpacing(10)
        lic_badge = QLabel("GPL-3.0-only")
        lic_badge.setStyleSheet("""
            background: #064E3B;
            color: #34D399;
            font-size: 11px;
            font-weight: 700;
            padding: 3px 10px;
            border-radius: 4px;
            border: 1px solid #059669;
        """)
        lic_name = QLabel(t("about.license_name"))
        lic_name.setStyleSheet(
            f"font-size: 13px; font-weight: 600; color: {Styles.TEXT};"
        )
        lic_name.setWordWrap(True)
        self.lbl_lic_name = lic_name
        lic_badge_row.addWidget(lic_badge)
        lic_badge_row.addWidget(lic_name, stretch=1)
        l_layout.addLayout(lic_badge_row)

        self.lbl_lic_para = QLabel(t("about.license_desc"))
        self.lbl_lic_para.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_SUBTLE}; line-height: 1.5;"
        )
        self.lbl_lic_para.setWordWrap(True)
        l_layout.addWidget(self.lbl_lic_para)

        lic_terms = QLabel(self._build_license_terms())
        lic_terms.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_SUBTLE}; line-height: 1.6;"
        )
        lic_terms.setTextFormat(Qt.TextFormat.RichText)
        lic_terms.setWordWrap(True)
        self.lbl_lic_desc = lic_terms
        l_layout.addWidget(lic_terms)

        lic_btn_row = QHBoxLayout()
        lic_btn_row.setSpacing(12)
        btn_view_lic = QPushButton(t("about.btn_open_license"))
        btn_view_lic.setStyleSheet(self._btn_link_style())
        btn_view_lic.setIcon(
            Icons.get_icon(
                "file",
                normal_color=Icons.DEFAULT_MUTED,
                active_color="#FFFFFF",
                size=14,
            )
        )
        btn_view_lic.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_view_lic.clicked.connect(self._open_license_file)
        self.btn_open_license = btn_view_lic
        lic_btn_row.addWidget(btn_view_lic)

        btn_cc_web = QPushButton(t("about.btn_web_deed"))
        btn_cc_web.setStyleSheet(self._btn_link_style())
        btn_cc_web.setIcon(
            Icons.get_icon(
                "globe",
                normal_color=Icons.DEFAULT_MUTED,
                active_color="#FFFFFF",
                size=14,
            )
        )
        btn_cc_web.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cc_web.clicked.connect(
            lambda: QDesktopServices.openUrl(
                QUrl("https://www.gnu.org/licenses/gpl-3.0.html")
            )
        )
        self.btn_web_deed = btn_cc_web
        lic_btn_row.addWidget(btn_cc_web)

        lic_btn_row.addStretch()
        l_layout.addLayout(lic_btn_row)

        layout.addWidget(lic_card)
        layout.addStretch()

        scroll.setWidget(container)
        page_layout.addWidget(scroll)
        return page

    @staticmethod
    def _build_license_terms() -> str:
        return (
            f"• <b>{t('about.perm_title')}:</b><br>"
            f"• {t('about.perm_1')}<br>"
            f"• {t('about.perm_2')}<br>"
            f"• {t('about.perm_3')}<br>"
            f"• <b>{t('about.restr_title')}:</b><br>"
            f"• {t('about.restr_1')}<br>"
            f"• {t('about.restr_2')}<br>"
            f"• {t('about.restr_3')}"
        )

    def _on_settings_lang_changed(self, index: int) -> None:
        code = self.cb_settings_lang.currentData()
        if code:
            self.i18n.set_language(code, save_to_config=True)
            if hasattr(self, "lbl_sidebar_lang"):
                self.lbl_sidebar_lang.setText(self._sidebar_lang_code())
            self._refresh_effective_language()

    def _refresh_effective_language(self) -> None:
        """
        Display which interface language is currently effective.

        "Auto (System)" follows the host system language, but if a specific
        language was configured previously, it takes precedence. This clarifies
        the active choice for the user.
        """
        configured = self.i18n.get_configured_language()
        if configured == "auto":
            code = self.i18n.detect_system_language()
            key = "settings.lang_effective_auto"
        else:
            code = configured if configured in self.i18n.SUPPORTED_LANGUAGES else "en"
            key = "settings.lang_effective"
        language = self.i18n.SUPPORTED_LANGUAGES.get(code, {}).get("native", code)

        if hasattr(self, "lbl_lang_effective"):
            self.lbl_lang_effective.setText(t(key, language=language))
        if hasattr(self, "btn_sidebar_lang"):
            if configured == "auto":
                self.btn_sidebar_lang.setToolTip(
                    t("topbar.lang_tooltip_effective", language=language)
                )
            else:
                self.btn_sidebar_lang.setToolTip(t("topbar.lang_tooltip"))

    def retranslate_ui(self) -> None:
        self.setWindowTitle(t("about.title"))
        if hasattr(self, "lbl_app_sub"):
            self.lbl_app_sub.setText(t("app.subtitle"))
        if hasattr(self, "cb_source_lang"):
            self.cb_source_lang.setItemText(0, t("home.lang_auto"))
        if hasattr(self, "cb_engine"):
            self.cb_engine.setItemText(0, t("home.engine_deepl"))
            self.cb_engine.setItemText(1, t("home.engine_google"))
            self.cb_engine.setItemText(2, t("home.engine_openai"))
        if hasattr(self, "nav_group_labels"):
            for label_widget, group_key in self.nav_group_labels:
                label_widget.setText(t(group_key).upper())
            self.lbl_engine_status.setText(self._engine_status_text())
            self.lbl_sidebar_lang.setText(self._sidebar_lang_code())
            self.sidebar_theme_seg.set_labels(
                t("settings.theme_dark"), t("settings.theme_light")
            )
        if hasattr(self, "cb_settings_lang"):
            self.cb_settings_lang.setItemText(0, t("settings.lang_auto"))
        self._refresh_effective_language()

        for btn in self.nav_buttons:
            key = btn.property("i18n_key")
            if key:
                btn.setText(_nav_label(key))

        if hasattr(self, "lbl_home_title"):
            self.lbl_home_title.setText(t("home.title"))
            self.lbl_home_sub.setText(t("home.subtitle"))
            self.lbl_src_lang.setText(t("home.source_lang"))
            self.lbl_tgt_lang.setText(t("home.target_lang"))
            self.lbl_engine.setText(t("home.engine"))
            self.card_translate.set_texts(
                t("home.translate_title"), t("home.translate_desc")
            )
            self.card_preserve.set_texts(t("home.format_title"), t("home.format_desc"))
            self.card_clean.set_texts(t("home.clean_title"), t("home.clean_desc"))
            self.card_parallel.set_texts(t("batch.title"), t("batch.subtitle"))
            self.btn_process.setText(t("home.btn_process"))
            self.lbl_home_pill.setText(t("home.pill_local"))
            self.lbl_home_kicker_lang.setText(t("home.kicker_language").upper())
            self.lbl_home_kicker_options.setText(t("home.kicker_options").upper())
            self.lbl_home_output_note.setText(t("home.output_note"))
            self.drop_zone.retranslate()

        if hasattr(self, "lbl_preview_title"):
            self.lbl_preview_title.setText(t("preview.title"))
            self.lbl_preview_sub.setText(t("preview.subtitle"))
            self.btn_open_orig.setText(t("preview.btn_open"))
            self.btn_export.setText(t("preview.btn_save"))
            self.btn_burn_in.setText(t("preview.btn_burn"))
            self.preview_search_input.setPlaceholderText(
                t("preview.search_placeholder")
            )
            self.lbl_autoscroll.setText(t("preview.autoscroll"))
            self.diff_viewer.retranslate()
            self.video_player.retranslate()
            self.diff_viewer.retranslate_header()

        if hasattr(self, "lbl_clean_title"):
            self.lbl_clean_title.setText(t("clean.title"))
            self.lbl_clean_sub.setText(t("clean.subtitle"))
            self.btn_fast_clean.setText(t("clean.btn_clean"))
            self.lbl_clean_pill.setText(t("clean.pill"))
            self.lbl_clean_kicker.setText(t("clean.kicker_applies").upper())
            for (title_label, desc_label), title_key, desc_key in zip(
                self.clean_info_cards,
                (
                    "clean.card_spam_title",
                    "clean.card_empty_title",
                    "clean.card_safe_title",
                ),
                (
                    "clean.card_spam_desc",
                    "clean.card_empty_desc",
                    "clean.card_safe_desc",
                ),
                strict=True,
            ):
                title_label.setText(t(title_key))
                desc_label.setText(t(desc_key))
            self.lbl_clean_cta_hint.setText(t("clean.cta_hint"))
            self.lbl_clean_output_note.setText(t("clean.output_note"))
            self.clean_drop_zone.retranslate()

        if hasattr(self, "lbl_convert_title"):
            self.lbl_convert_title.setText(t("convert.title"))
            self.lbl_convert_sub.setText(t("convert.subtitle"))
            self.lbl_convert_target.setText(t("convert.target_label"))
            self.lbl_convert_kicker.setText(t("convert.kicker").upper())
            for idx, fmt_key in enumerate(
                (
                    "convert.fmt_srt",
                    "convert.fmt_vtt",
                    "convert.fmt_ass",
                    "convert.fmt_txt",
                )
            ):
                self.cb_convert_format.setItemText(idx, t(fmt_key))
            for (_ext, desc_widget), desc_key in zip(
                self.convert_matrix_cards,
                (
                    "convert.fmt_srt_desc",
                    "convert.fmt_vtt_desc",
                    "convert.fmt_ass_desc",
                    "convert.fmt_txt_desc",
                ),
                strict=True,
            ):
                desc_widget.setText(t(desc_key))
            self.btn_run_convert.setText(t("convert.btn_convert"))
            self._refresh_convert_chrome()
            self.convert_drop_zone.retranslate()

        if hasattr(self, "lbl_transcribe_title"):
            self.lbl_transcribe_title.setText(t("transcribe.title"))
            self.lbl_transcribe_sub.setText(t("transcribe.subtitle"))
            if not getattr(self, "current_media_path", None):
                self.lbl_transcribe_file.setText(t("transcribe.no_file"))
            self.lbl_transcribe_model.setText(t("transcribe.model"))
            self.lbl_transcribe_lang.setText(t("transcribe.language"))
            self.lbl_transcribe_format.setText(t("transcribe.format"))
            self.lbl_transcribe_device.setText(t("transcribe.device"))
            self.btn_choose_media.setText(t("transcribe.btn_choose"))
            self.btn_start_transcribe.setText(t("transcribe.btn_start"))
            self.lbl_transcribe_cta_hint.setText(t("transcribe.cta_hint"))
            self.lbl_transcribe_kicker.setText(t("transcribe.kicker_params").upper())
            for combo, keys in (
                (
                    self.cb_transcribe_model,
                    (
                        "transcribe.model_tiny",
                        "transcribe.model_base",
                        "transcribe.model_small",
                        "transcribe.model_medium",
                        "transcribe.model_large",
                        "transcribe.model_turbo",
                    ),
                ),
                (
                    self.cb_transcribe_format,
                    ("transcribe.fmt_srt_name", "transcribe.fmt_vtt_name"),
                ),
                (
                    self.cb_transcribe_device,
                    (
                        "transcribe.device_auto",
                        "transcribe.device_cpu",
                        "transcribe.device_cuda",
                    ),
                ),
            ):
                for i, key in enumerate(keys):
                    combo.setItemText(i, t(key))
            self._sync_transcribe_combo_tags()
            self._refresh_transcribe_availability()

        if hasattr(self, "lbl_pipeline_title"):
            self.lbl_pipeline_title.setText(t("pipeline.title"))
            self.lbl_pipeline_sub.setText(t("pipeline.subtitle"))
            if not getattr(self, "pipeline_input_path", None):
                self.lbl_pipeline_file.setText(t("pipeline.no_file"))
            self.lbl_pipeline_model.setText(t("pipeline.model"))
            self.lbl_pipeline_lang.setText(t("pipeline.language"))
            self.lbl_pipeline_target.setText(t("pipeline.target"))
            self.lbl_pipeline_provider.setText(t("pipeline.provider"))
            self.lbl_pipeline_format.setText(t("pipeline.format"))
            self.lbl_pipeline_clean.setText(t("pipeline.clean"))
            self.lbl_pipeline_clean_desc.setText(t("pipeline.clean_desc"))
            self.lbl_pipeline_translate.setText(t("pipeline.translate"))
            self.lbl_pipeline_translate_desc.setText(t("pipeline.translate_desc"))
            self.lbl_pipeline_qa.setText(t("pipeline.qa"))
            self.lbl_pipeline_qa_desc.setText(t("pipeline.qa_desc"))
            self.lbl_pipeline_strict.setText(t("pipeline.strict"))
            self.lbl_pipeline_strict_desc.setText(t("pipeline.strict_desc"))
            self.lbl_pipeline_burn.setText(t("pipeline.burn"))
            self.lbl_pipeline_burn_desc.setText(t("pipeline.burn_desc"))
            for step_label, step_key in zip(
                self.pipeline_step_labels,
                [
                    "pipeline.step_transcribe",
                    "pipeline.step_clean",
                    "pipeline.step_analytics",
                    "pipeline.step_qa",
                    "pipeline.step_translate",
                    "pipeline.step_export",
                ],
                strict=True,
            ):
                step_label.setText(t(step_key))
            self.btn_choose_pipeline.setText(t("pipeline.btn_choose"))
            self.btn_choose_video_out.setText(t("pipeline.btn_video_out"))
            self.btn_start_pipeline.setText(t("pipeline.btn_start"))

        if hasattr(self, "lbl_batch_title"):
            self.lbl_batch_title.setText(t("batch.title"))
            self.lbl_batch_sub.setText(t("batch.subtitle"))
            self.btn_add_batch.setText(t("batch.btn_add"))
            self.btn_clear_batch.setText(t("batch.btn_clear"))
            self.batch_table.setHorizontalHeaderLabels(
                [
                    t("batch.col_file"),
                    t("batch.col_size"),
                    t("batch.col_format"),
                    t("batch.col_status"),
                ]
            )
            self.btn_start_batch.setText(t("batch.btn_start"))

        if hasattr(self, "lbl_settings_title"):
            self.lbl_settings_title.setText(t("settings.title"))
            self.lbl_appearance_title.setText(t("settings.appearance_title"))
            self.lbl_theme_label.setText(t("settings.theme_label"))
            self.btn_theme_dark.setText(t("settings.theme_dark"))
            self.btn_theme_light.setText(t("settings.theme_light"))
            self.btn_theme_auto.setText(t("settings.theme_auto"))
            self.lbl_lang_card_title.setText(t("settings.lang_card_title"))
            self.lbl_lang_card_desc.setText(t("settings.lang_card_desc"))
            self.lbl_deepl_title.setText(t("settings.deepl_title"))
            self.lbl_deepl_desc.setText(t("settings.deepl_desc"))
            self.txt_deepl_key.setPlaceholderText(t("settings.deepl_placeholder"))
            self.rb_deepl_free.setText(t("settings.deepl_free"))
            self.rb_deepl_pro.setText(t("settings.deepl_pro"))
            self.lbl_openai_title.setText(t("settings.openai_title"))
            self.txt_openai_key.setPlaceholderText(t("settings.openai_key_placeholder"))
            self.txt_openai_url.setPlaceholderText(t("settings.openai_url_placeholder"))
            self.txt_openai_model.setPlaceholderText(
                t("settings.openai_model_placeholder")
            )
            self._refresh_api_key_toggles()
            self.btn_save_settings.setText(t("settings.btn_save"))

        if hasattr(self, "lbl_completed_title"):
            self.lbl_completed_title.setText(t("completed.title"))
            self.lbl_completed_sub.setText(t("completed.subtitle"))
            self.card_lines.set_label(t("completed.card_lines"))
            self.card_deleted.set_label(t("completed.card_deleted"))
            self.card_time.set_label(t("completed.card_time"))
            self.btn_open_file.setText(t("completed.btn_open_file"))
            self.btn_open_folder.setText(t("completed.btn_open_folder"))
            self.btn_to_preview.setText(t("completed.btn_to_preview"))
            self.lbl_completed_qa_title.setText(t("completed.qa_title"))
            if hasattr(self, "_completed_qa"):
                self._set_completed_qa(*self._completed_qa)
            self.lbl_summary_head.setText(t("completed.summary_title"))
            self.lbl_sum1.setText(t("completed.sum1"))
            self.lbl_sum2.setText(t("completed.sum2"))
            self.lbl_sum3.setText(t("completed.sum3"))

        if hasattr(self, "lbl_about_status"):
            self.lbl_about_title.setText(t("about.title"))
            self.lbl_version_badge.setText(t("about.version_pill"))
            self.lbl_about_status.setText(t("about.status"))
            self.lbl_about_desc.setText(t("about.desc"))
            self.lbl_dev_title.setText(t("about.author_title"))
            self.lbl_dev_role.setText(
                f"{t('about.author_role')} · {t('about.author_location')}"
            )
            self.lbl_dev_bio.setText(t("about.author_bio"))
            self.btn_github.setText(t("about.btn_profile") + " (@marodriguezd)")
            self.btn_repo.setText(t("about.btn_repo") + " (SRT4U)")
            self.lbl_lic_title.setText(t("about.license_title"))
            self.lbl_lic_name.setText(t("about.license_name"))
            self.lbl_lic_para.setText(t("about.license_desc"))
            self.lbl_lic_desc.setText(self._build_license_terms())
            self.btn_open_license.setText(t("about.btn_open_license"))
            self.btn_web_deed.setText(t("about.btn_web_deed"))

        if hasattr(self, "lbl_history_title"):
            self.lbl_history_title.setText(t("history.title"))
            self.lbl_history_sub.setText(t("history.subtitle"))
            self.btn_history_refresh.setText(t("history.refresh"))
            self.lbl_history_empty.setText(t("history.empty"))
            self._refresh_history()

        # Reapply theme tint in case any view redefined inline colors during retranslation
        Styles.retint_inline_text(self.central_widget, self.dark_mode)
