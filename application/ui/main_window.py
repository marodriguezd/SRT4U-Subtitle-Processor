import copy
import os
import sys
import threading
import time
from fractions import Fraction
from typing import Dict, List, Optional, Tuple, TypeGuard, Union, cast

from PyQt6.QtCore import QSize, Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QCloseEvent, QDesktopServices, QFont, QGuiApplication
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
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
from ..services.embedded_subtitle_service import (
    EmbeddedProbe,
    EmbeddedSubtitleError,
    EmbeddedSubtitleService,
    EmbeddedTrack,
    ExtractionResult,
)
from ..services.i18n_service import get_i18n, t
from ..services.media_pipeline import (
    MediaPipeline,
    PipelineConfig,
    PipelineConfigError,
    PipelineResult,
    record_pipeline_result,
)
from ..services.merge_split_service import (
    MergeResult,
    MergeSplitError,
    MergeSplitService,
    SplitResult,
    parse_split_time,
)
from ..services.qa_repair_service import (
    REPORT_ONLY_REASONS,
    SAFE_RULES,
    SOURCE_LEVEL_REASON,
    FileRepairResult,
    QARepairError,
    QARepairService,
    finding_key,
    reason_for,
)
from ..services.studio_edit_service import CueMatch, StudioEditError
from ..services.subtitle_qa import QAFinding, QAReport
from ..services.subtitle_service import (
    ProcessingResult,
    SubtitleCancelledError,
    SubtitleFileTooLargeError,
    SubtitleItem,
    SubtitleService,
    ensure_local_subtitle_size,
    fps_conversion_factor,
    parse_scale_factor,
    read_subtitle_file,
)
from ..services.transcription_hotwords import (
    HotwordRule,
    load_user_rules,
    save_user_rules,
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
    LameSpec,
    button_spec,
    card_spec,
    card_white_spec,
    confirm_spec,
    container_spec,
    input_spec,
    sub_card_spec,
    well_spec,
)
from .message_boxes import ThemedMessageBox
from .styles import Styles
from .widgets import (
    AcousticChamber,
    Divider,
    DropZone,
    FlowLayout,
    LogoBadge,
    MetricCard,
    ModernToggle,
    NavButton,
    OptionCard,
    PillHolder,
    ProgressModal,
    RowBorderDelegate,
    SelectableOption,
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


def _left_align_header(table: QTableWidget) -> None:
    """Design table headers are left aligned (Qt centres them)."""
    for column in range(table.columnCount()):
        item = table.horizontalHeaderItem(column)
        if item is not None:
            item.setTextAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )


_KNOWN_HISTORY_OPS = {
    "history.op_process",
    "history.op_analyze",
    "history.op_qa",
    "history.op_benchmark",
    "history.op_transcription",
    "history.op_pipeline",
}

_KNOWN_PROVIDERS = {
    "pipeline.provider_marian",
    "pipeline.provider_google",
    "pipeline.provider_deepl",
    "pipeline.provider_openai",
    "pipeline.provider_ollama",
    "pipeline.provider_llm",
}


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
        engine: str = "marian",
        target_format: Optional[str] = None,
        parallel: bool = True,
        shift_ms: int = 0,
        scale_factor: Optional[Fraction] = None,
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
        self.shift_ms = shift_ms
        self.scale_factor = scale_factor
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
                shift_ms=self.shift_ms,
                scale_factor=self.scale_factor,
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


class EmbeddedProbeWorker(QThread):
    """Container probing off the UI thread (same shape as A1 workers)."""

    completed = pyqtSignal(object)
    failed = pyqtSignal(object)

    def __init__(self, service: EmbeddedSubtitleService, file_path: str) -> None:
        super().__init__()
        self.service = service
        self.file_path = file_path

    def run(self) -> None:
        try:
            self.completed.emit(self.service.probe_tracks(self.file_path))
        except Exception as exc:
            logger.exception("Embedded probe failed")
            self.failed.emit(exc)


class EmbeddedExtractWorker(QThread):
    """Embedded-track extraction off the UI thread (same shape as A1 workers)."""

    completed = pyqtSignal(object)
    failed = pyqtSignal(object)

    def __init__(
        self,
        service: EmbeddedSubtitleService,
        file_path: str,
        track: Optional[EmbeddedTrack],
        output_format: Optional[str],
    ) -> None:
        super().__init__()
        self.service = service
        self.file_path = file_path
        self.track = track
        self.output_format = output_format

    def run(self) -> None:
        try:
            result = self.service.extract(
                self.file_path,
                track=self.track,
                output_format=self.output_format,
            )
            self.completed.emit(result)
        except Exception as exc:
            logger.exception("Embedded extraction failed")
            self.failed.emit(exc)


class MergeSplitWorker(QThread):
    """Merge or split off the UI thread (same shape as A1 workers)."""

    completed = pyqtSignal(object)
    failed = pyqtSignal(object)

    def __init__(
        self,
        service: MergeSplitService,
        operation: str,
        input_paths: List[str],
        at_ms: Optional[int] = None,
        cue_count: Optional[int] = None,
    ) -> None:
        super().__init__()
        self.service = service
        self.operation = operation
        self.input_paths = input_paths
        self.at_ms = at_ms
        self.cue_count = cue_count

    def run(self) -> None:
        try:
            if self.operation == "merge":
                result: Union[MergeResult, SplitResult] = self.service.merge(
                    self.input_paths
                )
            else:
                result = self.service.split(
                    self.input_paths[0], at_ms=self.at_ms, cue_count=self.cue_count
                )
            self.completed.emit(result)
        except Exception as exc:
            logger.exception("Merge/split failed")
            self.failed.emit(exc)


class QARepairWorker(QThread):
    """QA repair of the completed file off the UI thread."""

    completed = pyqtSignal(object)
    failed = pyqtSignal(object)

    def __init__(
        self,
        service: QARepairService,
        path: str,
        only_finding: Optional[Tuple[str, int]] = None,
    ) -> None:
        super().__init__()
        self.service = service
        self.path = path
        self.only_finding = only_finding

    def run(self) -> None:
        try:
            result = self.service.repair_file(self.path, only_finding=self.only_finding)
            self.completed.emit(result)
        except Exception as exc:
            logger.exception("QA repair failed")
            self.failed.emit(exc)


class TranscribeWorker(QThread):
    """Transcription off the UI thread with graceful cancellation."""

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
        provider: str = "cohere",
    ) -> None:
        super().__init__()
        self.service = service
        self.media_path = media_path
        self.model = model
        self.language = language
        self.device = device
        self.provider = provider
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        def callback(event_name: str, payload: object) -> None:
            self.step_updated.emit(event_name, payload)

        try:
            result = self.service.transcribe_file(
                self.media_path,
                provider_name=self.provider,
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

        self.config_service = ConfigService()
        # Theme is restored before any widget exists, so the window is
        # born already wearing the saved mode instead of flashing dark.
        self.theme_mode = self._stored_theme_mode()
        self.dark_mode = self._resolve_dark_mode(self.theme_mode)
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
        self.extract_media_path: Optional[str] = None
        self.extract_probe: Optional[EmbeddedProbe] = None
        self.embedded_service = EmbeddedSubtitleService()
        self.mergesplit_service = MergeSplitService()
        self.qa_repair_service = QARepairService()
        self.qa_context_path: Optional[str] = None
        self.mergesplit_second_path: Optional[str] = None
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
        self.btn_sidebar_lang.setProperty("class", "btn-30")
        self.btn_sidebar_lang.setFixedHeight(32)
        self.btn_sidebar_lang.setMinimumWidth(76)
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

    def _stored_theme_mode(self) -> str:
        """Saved theme mode, with any unknown value falling back to dark."""
        mode = self.config_service.get("theme_mode", "dark")
        if mode in ("dark", "light", "auto"):
            return str(mode)
        return "dark"

    @staticmethod
    def _resolve_dark_mode(mode: str) -> bool:
        """Effective dark flag for a theme mode; auto follows the OS scheme."""
        if mode == "light":
            return False
        if mode == "dark":
            return True
        hints = QGuiApplication.styleHints()
        scheme = hints.colorScheme() if hints is not None else Qt.ColorScheme.Dark
        return scheme != Qt.ColorScheme.Light

    def _set_theme_mode(self, mode: str) -> None:
        self.theme_mode = mode
        self.dark_mode = self._resolve_dark_mode(mode)
        self.config_service.set("theme_mode", mode)
        self._apply_theme()
        self._sync_theme_segmented()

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
            "lbl_pipeline_model",
            "lbl_pipeline_lang",
            "lbl_pipeline_target",
            "lbl_pipeline_provider",
            "lbl_pipeline_format",
        ):
            field_label = getattr(self, attr, None)
            if field_label is not None:
                field_label.setStyleSheet(
                    f"font-size: 11.5px; font-weight: 600; color: {field_color};"
                )
        if hasattr(self, "sidebar_theme_seg"):
            self.sidebar_theme_seg.set_dark_active(self.dark_mode)
        for zone_attr in ("drop_zone", "clean_drop_zone", "convert_drop_zone"):
            zone = getattr(self, zone_attr, None)
            if zone is not None:
                zone.refresh_theme()
        player = getattr(self, "video_player", None)
        if player is not None:
            player.refresh_theme()
        if hasattr(self, "rb_deepl_free") and hasattr(self, "rb_deepl_pro"):
            self._select_deepl_plan(self.rb_deepl_pro.isChecked())
        if hasattr(self, "btn_toggle_deepl_key"):
            self._sync_api_key_toggle(self.btn_toggle_deepl_key, self.txt_deepl_key)
        if hasattr(self, "btn_toggle_openai_key"):
            self._sync_api_key_toggle(self.btn_toggle_openai_key, self.txt_openai_key)
        subtle = Styles.TEXT_SUBTLE if self.dark_mode else Styles.TEXT_SUBTLE_LIGHT
        open_orig = getattr(self, "btn_open_orig", None)
        if open_orig is not None:
            open_orig.setIcon(
                Icons.get_icon(
                    "folder", normal_color=subtle, active_color=subtle, size=14
                )
            )
        burn = getattr(self, "btn_burn_in", None)
        if burn is not None:
            flame = "#85D7AE" if self.dark_mode else "#146655"
            burn.setIcon(
                Icons.get_icon("flame", normal_color=flame, active_color=flame, size=14)
            )
        search = getattr(self, "preview_search_input", None)
        if search is not None and search.actions():
            hint_color = "#8C9E97" if self.dark_mode else "#53655E"
            search.actions()[0].setIcon(
                Icons.get_icon(
                    "search",
                    normal_color=hint_color,
                    active_color=hint_color,
                    size=14,
                )
            )
        hint_text = "#8C9E97" if self.dark_mode else "#53655E"
        clean_hint = getattr(self, "lbl_clean_cta_hint", None)
        if clean_hint is not None:
            sheet = f"font-size: 12px; color: {hint_text};"
            clean_hint.setStyleSheet(sheet)
            clean_hint.setProperty("_theme_source_style", sheet)
        band_icon = getattr(self, "batch_hint_icon", None)
        if band_icon is not None:
            band_icon.setPixmap(
                Icons.get_pixmap(
                    "upload",
                    color="#85D7AE" if self.dark_mode else "#146655",
                    size=15,
                )
            )
        for note_attr in ("lbl_home_output_note", "lbl_pipeline_cta_note"):
            note = getattr(self, note_attr, None)
            if note is not None:
                sheet = f"font-size: 12px; color: {hint_text};"
                note.setStyleSheet(sheet)
                note.setProperty("_theme_source_style", sheet)
        for note_attr in ("lbl_convert_output_note", "lbl_clean_output_note"):
            note = getattr(self, note_attr, None)
            if note is not None:
                # File-mask notes are mono: a real monospace is chosen via
                # the font style hint (no mono face is bundled to name).
                mono = QFont("JetBrains Mono")
                mono.setStyleHint(QFont.StyleHint.Monospace)
                mono.setPixelSize(12)
                note.setFont(mono)
                sheet = f"font-size: 11.5px; color: {hint_text};"
                note.setStyleSheet(sheet)
                note.setProperty("_theme_source_style", sheet)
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
        cancel_batch = getattr(self, "btn_cancel_batch", None)
        if cancel_batch is not None:
            cancel_batch.setStyleSheet(
                f"color: {'#F4948C' if self.dark_mode else '#AF302B'};"
            )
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
        for attr in (
            "btn_process",
            "btn_fast_clean",
            "btn_run_convert",
            "btn_start_transcribe",
            "btn_start_pipeline",
            "btn_save_settings",
        ):
            cta = getattr(self, attr, None)
            if cta is not None:
                cta.setFixedHeight(44)
        self._switch_page(self.stack.currentIndex())

    def _build_home_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(34, 26, 34, 30)

        # Centered container to avoid excessive stretching in tiling window managers (dwm)
        container = QWidget()
        container.setMaximumWidth(860)
        container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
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
        self.lbl_home_pill.set_kind("ready")
        self.lbl_home_pill.set_dot(True)
        header_row.addLayout(header_text, stretch=1)
        header_row.addWidget(self.lbl_home_pill, alignment=Qt.AlignmentFlag.AlignTop)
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
        self.cb_engine.addItem(t("home.engine_marian"), "marian")
        self.cb_engine.addItem(t("home.engine_deepl"), "deepl")
        self.cb_engine.addItem(t("home.engine_google"), "google")
        self.cb_engine.addItem(t("home.engine_openai"), "openai")
        engine_box.addWidget(self.lbl_engine)
        engine_box.addWidget(self.cb_engine)
        self.cb_engine.set_status_dot(True)

        sel_layout.addLayout(src_box)
        sel_layout.addLayout(tgt_box)
        sel_layout.addLayout(engine_box)
        layout.addWidget(selector_card)

        self.lbl_home_kicker_options = _make_kicker(t("home.kicker_options"))
        layout.addWidget(self.lbl_home_kicker_options)
        # 2x2 options grid
        grid_layout = QGridLayout()
        grid_layout.setSpacing(14)

        self.toggle_translate = ModernToggle(checked=True)
        self.toggle_preserve = ModernToggle(checked=True)
        self.toggle_clean = ModernToggle(checked=True)
        self.toggle_parallel = ModernToggle(checked=True)
        # Translate/parallel used to be session-only (audit D6): persist on change.
        self.toggle_translate.toggled.connect(self._persist_home_toggles)
        self.toggle_parallel.toggled.connect(self._persist_home_toggles)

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
        layout.addLayout(grid_layout)

        cta_row = QHBoxLayout()
        self.btn_process = LameButton(t("home.btn_process"))
        self.btn_process.set_role("affirmative")
        self.btn_process.setProperty("class", "btn-lg")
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
        head_row.addWidget(self.lbl_studio_pill, alignment=Qt.AlignmentFlag.AlignTop)
        self.lbl_preview_sub_counter = LamePill(t("preview.sub_count_zero"), "ready")
        head_row.addWidget(
            self.lbl_preview_sub_counter, alignment=Qt.AlignmentFlag.AlignTop
        )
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
        self.preview_search_input.setProperty("class", "search-sm")
        self.preview_search_input.setFixedSize(210, 34)
        self.preview_search_input.addAction(
            Icons.get_icon(
                "search",
                normal_color=Styles.TEXT_FAINT,
                active_color=Styles.TEXT_FAINT,
                size=14,
            ),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.preview_search_input.textChanged.connect(self._on_preview_search_changed)
        # Typing must not run a visibility pass over every cue per keystroke:
        # the counter updates immediately and the relayout is debounced (A3).
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(150)
        self._search_timer.timeout.connect(self._apply_preview_filter)
        self._pending_search = ""
        tb_layout.addWidget(self.preview_search_input)

        self.lbl_autoscroll = QLabel(t("preview.autoscroll"))
        self.lbl_autoscroll.setStyleSheet(
            f"font-size: 11.5px; font-weight: 500; color: {Styles.TEXT_SUBTLE};"
        )
        tb_layout.addWidget(self.lbl_autoscroll)
        self.tgl_autoscroll = ModernToggle(checked=True)
        tb_layout.addWidget(self.tgl_autoscroll)

        page_layout.addWidget(toolbar)

        find_bar = LameFrame(card_spec)
        fb_layout = QHBoxLayout(find_bar)
        fb_layout.setContentsMargins(12, 8, 12, 8)
        fb_layout.setSpacing(10)

        self.studio_find_input = LameLineEdit()
        self.studio_find_input.setPlaceholderText(t("studio.find_placeholder"))
        self.studio_find_input.setFixedSize(210, 34)
        fb_layout.addWidget(self.studio_find_input)

        self.studio_replace_input = LameLineEdit()
        self.studio_replace_input.setPlaceholderText(t("studio.replace_placeholder"))
        self.studio_replace_input.setFixedSize(210, 34)
        fb_layout.addWidget(self.studio_replace_input)

        self.lbl_find_case = QLabel(t("studio.case_sensitive"))
        self.lbl_find_case.setStyleSheet(
            f"font-size: 11.5px; font-weight: 500; color: {Styles.TEXT_SUBTLE};"
        )
        fb_layout.addWidget(self.lbl_find_case)
        # The page's filter search is case-insensitive; the panel opens
        # the same way and the toggle opts into exact case.
        self.tgl_find_case = ModernToggle(checked=False)
        fb_layout.addWidget(self.tgl_find_case)

        def _find_button(text_key: str) -> LameButton:
            button = LameButton()
            button.set_role("neutral")
            button.setProperty("class", "btn-sm")
            button.setFixedHeight(34)
            button.setText(t(text_key))
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            return button

        self.btn_find_next = _find_button("studio.btn_find_next")
        self.btn_find_next.clicked.connect(self._on_find_next)
        fb_layout.addWidget(self.btn_find_next)
        self.btn_replace_one = _find_button("studio.btn_replace")
        self.btn_replace_one.clicked.connect(self._on_replace_current)
        fb_layout.addWidget(self.btn_replace_one)
        self.btn_replace_all = _find_button("studio.btn_replace_all")
        self.btn_replace_all.clicked.connect(self._on_replace_all)
        fb_layout.addWidget(self.btn_replace_all)

        self.lbl_find_feedback = QLabel("")
        self.lbl_find_feedback.setStyleSheet(
            f"font-size: 11.5px; font-weight: 500; color: {Styles.TEXT_SUBTLE};"
        )
        fb_layout.addWidget(self.lbl_find_feedback)
        fb_layout.addStretch()
        page_layout.addWidget(find_bar)

        self._find_cursor: Tuple[int, int] = (0, 0)
        self._current_match: Optional[CueMatch] = None

        splitter = QSplitter(Qt.Orientation.Vertical)
        self.studio_splitter = splitter
        splitter.setHandleWidth(8)
        splitter.setStyleSheet("""
            QSplitter::handle:vertical {
                background-color: transparent;
                height: 8px;
            }
            QSplitter::handle:vertical:hover {
                background-color: transparent;
            }
        """)

        self.video_player = VideoPreviewPlayer()
        deck_card = LameFrame(card_white_spec)
        deck_layout = QVBoxLayout(deck_card)
        deck_layout.setContentsMargins(14, 14, 14, 14)
        deck_layout.addWidget(self.video_player)
        self.diff_viewer = SubtitleDiffViewer()

        self.diff_viewer.subtitles_edited.connect(self._on_subtitles_edited)
        self.diff_viewer.edit_rejected.connect(self._on_studio_edit_rejected)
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
        page_layout.setContentsMargins(34, 26, 34, 30)
        container = QWidget()
        container.setMaximumWidth(860)
        container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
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
        clean_header.addLayout(clean_header_text, stretch=1)
        self.lbl_clean_pill = LamePill(t("clean.pill"))
        self.lbl_clean_pill.set_kind("neutral")
        clean_header.addWidget(self.lbl_clean_pill, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addLayout(clean_header)

        self.clean_drop_zone = DropZone()
        self.clean_drop_zone.set_empty_icon("clean")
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
            info_card.setMinimumHeight(108)
            info_layout = QVBoxLayout(info_card)
            info_layout.setContentsMargins(14, 12, 14, 12)
            info_layout.setSpacing(6)
            icon_label = QLabel()
            icon_label.setPixmap(Icons.get_pixmap(icon_name, color=icon_color, size=15))
            title_label = QLabel(t(title_key))
            title_label.setStyleSheet(
                f"font-size: 12.8px; font-weight: 600; color: {Styles.TEXT};"
            )
            title_row = QHBoxLayout()
            title_row.setSpacing(7)
            title_row.addWidget(icon_label)
            title_row.addWidget(title_label)
            title_row.addStretch()
            desc_label = QLabel(t(desc_key))
            desc_label.setStyleSheet(f"font-size: 12px; color: {Styles.TEXT_MUTED};")
            desc_label.setWordWrap(True)
            info_layout.addLayout(title_row)
            info_layout.addWidget(desc_label)
            info_layout.addStretch()
            cards_row.addWidget(info_card)
            self.clean_info_cards.append((title_label, desc_label))
        removes_layout.addLayout(cards_row)
        removes_card.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum
        )
        layout.addWidget(removes_card)

        clean_cta_row = QHBoxLayout()
        clean_cta_row.setSpacing(12)
        self.btn_fast_clean = LameButton(t("clean.btn_clean"))
        self.btn_fast_clean.set_role("affirmative")
        self.btn_fast_clean.setProperty("class", "btn-lg")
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
        self.lbl_clean_cta_hint.setMinimumWidth(
            self.lbl_clean_cta_hint.fontMetrics().horizontalAdvance(t("clean.cta_hint"))
            + 24
        )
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
        page_layout.setContentsMargins(34, 26, 34, 30)
        container = QWidget()
        container.setMaximumWidth(860)
        container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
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
        convert_header.addLayout(convert_header_text, stretch=1)
        self.lbl_convert_pill = LamePill("")
        self.lbl_convert_pill.set_kind("info")
        self.lbl_convert_pill.hide()
        convert_header.addWidget(
            self.lbl_convert_pill, alignment=Qt.AlignmentFlag.AlignTop
        )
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
        c_layout = QVBoxLayout()
        c_layout.setSpacing(6)
        self.lbl_convert_target = QLabel(t("convert.target_label"))
        self.lbl_convert_target.setStyleSheet(
            f"font-size: 11.5px; font-weight: 600; color: {Styles.FIELD_LABEL_DARK};"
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
        c_outer.addLayout(c_layout)

        matrix_row = QHBoxLayout()
        matrix_row.setSpacing(10)
        self.convert_matrix_cards: List[Tuple[QLabel, QLabel]] = []
        self.convert_matrix_frames: List[LameFrame] = []
        self.convert_matrix_checks: List[QLabel] = []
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
            check_widget = QLabel()
            check_widget.setPixmap(
                Icons.get_pixmap("check", color=Styles.PRIMARY, size=13)
            )
            check_widget.hide()
            ext_row = QHBoxLayout()
            ext_row.setSpacing(6)
            ext_row.addWidget(ext_widget)
            ext_row.addWidget(check_widget)
            ext_row.addStretch()
            desc_widget = QLabel(t(desc_key))
            desc_widget.setStyleSheet(f"font-size: 11px; color: {Styles.TEXT_MUTED};")
            desc_widget.setWordWrap(True)
            cell_layout.addLayout(ext_row)
            cell_layout.addWidget(desc_widget)
            matrix_row.addWidget(cell)
            self.convert_matrix_cards.append((ext_widget, desc_widget))
            self.convert_matrix_frames.append(cell)
            self.convert_matrix_checks.append(check_widget)
        c_outer.addLayout(matrix_row)
        layout.addWidget(conv_card)

        convert_cta_row = QHBoxLayout()
        self.btn_run_convert = LameButton(t("convert.btn_convert"))
        self.btn_run_convert.set_role("affirmative")
        self.btn_run_convert.setProperty("class", "btn-lg")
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

        retime_card = LameFrame(card_spec)
        r_outer = QVBoxLayout(retime_card)
        r_outer.setContentsMargins(18, 16, 18, 16)
        r_outer.setSpacing(12)
        self.lbl_retime_kicker = _make_kicker(t("retime.kicker"))
        r_outer.addWidget(self.lbl_retime_kicker)
        field_style = (
            f"font-size: 11.5px; font-weight: 600; color: {Styles.FIELD_LABEL_DARK};"
        )
        mode_row = QHBoxLayout()
        mode_row.setSpacing(10)
        self.lbl_retime_mode = QLabel(t("retime.mode_label"))
        self.lbl_retime_mode.setStyleSheet(field_style)
        mode_row.addWidget(self.lbl_retime_mode)
        self.cb_retime_mode = LameComboBox()
        for mode_key, mode_code in (
            ("retime.mode_fps", "fps"),
            ("retime.mode_shift", "shift"),
            ("retime.mode_scale", "scale"),
        ):
            self.cb_retime_mode.addItem(t(mode_key), mode_code)
        self.cb_retime_mode.setFixedWidth(340)
        mode_row.addWidget(self.cb_retime_mode)
        mode_row.addStretch()
        r_outer.addLayout(mode_row)

        self.retime_rows: Dict[str, QWidget] = {}
        self.retime_fields: Dict[str, QLineEdit] = {}
        self.retime_field_labels: Dict[str, QLabel] = {}
        for mode_code, fields in (
            ("shift", (("retime.shift_label", "shift_ms", "1000"),)),
            ("scale", (("retime.scale_label", "scale", "1.0427083"),)),
            (
                "fps",
                (
                    ("retime.fps_from_label", "fps_from", "23.976"),
                    ("retime.fps_to_label", "fps_to", "25"),
                ),
            ),
        ):
            row_widget = QWidget()
            row_layout = QHBoxLayout(row_widget)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(10)
            for label_key, field_name, example in fields:
                field_label = QLabel(t(label_key))
                field_label.setStyleSheet(field_style)
                row_layout.addWidget(field_label)
                field = QLineEdit()
                field.setPlaceholderText(example)
                field.setFixedWidth(160)
                row_layout.addWidget(field)
                self.retime_fields[field_name] = field
                self.retime_field_labels[field_name] = field_label
            row_layout.addStretch()
            self.retime_rows[mode_code] = row_widget
            r_outer.addWidget(row_widget)
        self.retime_fields["fps_from"].setText("23.976")
        self.retime_fields["fps_to"].setText("25")
        self.cb_retime_mode.currentIndexChanged.connect(
            lambda _i: self._sync_retime_mode()
        )
        self._sync_retime_mode()
        layout.addWidget(retime_card)

        retime_cta_row = QHBoxLayout()
        retime_cta_row.setSpacing(12)
        self.btn_run_retime = LameButton(t("retime.btn_apply"))
        self.btn_run_retime.set_role("affirmative")
        self.btn_run_retime.setProperty("class", "btn-lg")
        self.btn_run_retime.setFixedHeight(44)
        self.btn_run_retime.setIcon(
            Icons.get_icon(
                "clock", normal_color="#C4EEB2", active_color="#C4EEB2", size=15
            )
        )
        self.btn_run_retime.setIconSize(QSize(15, 15))
        self.btn_run_retime.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_run_retime.setEnabled(False)
        self.btn_run_retime.clicked.connect(self._run_retiming)
        retime_cta_row.addWidget(self.btn_run_retime)
        retime_cta_row.addStretch()
        layout.addLayout(retime_cta_row)

        extract_card = LameFrame(card_spec)
        e_outer = QVBoxLayout(extract_card)
        e_outer.setContentsMargins(18, 16, 18, 16)
        e_outer.setSpacing(12)
        self.lbl_extract_kicker = _make_kicker(t("extract.kicker"))
        e_outer.addWidget(self.lbl_extract_kicker)

        file_row = QHBoxLayout()
        file_row.setSpacing(12)
        extract_file_texts = QVBoxLayout()
        extract_file_texts.setSpacing(2)
        self.lbl_extract_file = QLabel(t("extract.no_file"))
        self.lbl_extract_file.setStyleSheet(
            f"font-size: 13.5px; font-weight: 600; color: {Styles.TEXT};"
        )
        self.lbl_extract_file_meta = QLabel("")
        self.lbl_extract_file_meta.setStyleSheet(
            "font-family: 'JetBrains Mono'; font-size: 11.5px;"
            f" color: {Styles.TEXT_MUTED};"
        )
        extract_file_texts.addWidget(self.lbl_extract_file)
        extract_file_texts.addWidget(self.lbl_extract_file_meta)
        file_row.addLayout(extract_file_texts, stretch=1)
        self.btn_choose_extract = LameButton(t("extract.btn_choose"))
        self.btn_choose_extract.set_role("neutral")
        self.btn_choose_extract.setProperty("class", "btn-sm")
        self.btn_choose_extract.setFixedHeight(34)
        self.btn_choose_extract.setIcon(
            Icons.get_icon(
                "folder",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
                size=14,
            )
        )
        self.btn_choose_extract.clicked.connect(self._choose_extract_file)
        file_row.addWidget(self.btn_choose_extract)
        e_outer.addLayout(file_row)

        track_row = QHBoxLayout()
        track_row.setSpacing(12)
        self.lbl_extract_track = QLabel(t("extract.track_label"))
        self.lbl_extract_track.setStyleSheet(field_style)
        track_row.addWidget(self.lbl_extract_track)
        self.cb_extract_track = LameComboBox()
        self.cb_extract_track.setFixedWidth(340)
        self.cb_extract_track.setEnabled(False)
        track_row.addWidget(self.cb_extract_track)
        track_row.addStretch()
        e_outer.addLayout(track_row)

        format_row = QHBoxLayout()
        format_row.setSpacing(12)
        self.lbl_extract_format = QLabel(t("extract.format_label"))
        self.lbl_extract_format.setStyleSheet(field_style)
        format_row.addWidget(self.lbl_extract_format)
        self.cb_extract_format = LameComboBox()
        self.cb_extract_format.addItem(t("extract.fmt_native"), "")
        for fmt_key, fmt_code in (
            ("convert.fmt_srt", "srt"),
            ("convert.fmt_vtt", "vtt"),
            ("convert.fmt_ass", "ass"),
        ):
            self.cb_extract_format.addItem(t(fmt_key), fmt_code)
        self.cb_extract_format.setFixedWidth(340)
        format_row.addWidget(self.cb_extract_format)
        format_row.addStretch()
        e_outer.addLayout(format_row)

        self.lbl_extract_image_note = QLabel("")
        self.lbl_extract_image_note.setStyleSheet(
            f"font-size: 11.5px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_extract_image_note.setWordWrap(True)
        self.lbl_extract_image_note.hide()
        e_outer.addWidget(self.lbl_extract_image_note)
        layout.addWidget(extract_card)

        extract_cta_row = QHBoxLayout()
        extract_cta_row.setSpacing(12)
        self.btn_run_extract = LameButton(t("extract.btn_extract"))
        self.btn_run_extract.set_role("affirmative")
        self.btn_run_extract.setProperty("class", "btn-lg")
        self.btn_run_extract.setFixedHeight(44)
        self.btn_run_extract.setIcon(
            Icons.get_icon(
                "convert",
                normal_color="#C4EEB2",
                active_color="#C4EEB2",
                size=15,
            )
        )
        self.btn_run_extract.setIconSize(QSize(15, 15))
        self.btn_run_extract.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_run_extract.setEnabled(False)
        self.btn_run_extract.clicked.connect(self._run_extract)
        extract_cta_row.addWidget(self.btn_run_extract)
        extract_cta_row.addStretch()
        self.lbl_extract_output_note = QLabel("")
        self.lbl_extract_output_note.setStyleSheet(
            "font-family: 'JetBrains Mono', 'Consolas', monospace;"
            f" font-size: 11.5px; color: {Styles.TEXT_MUTED};"
        )
        extract_cta_row.addWidget(self.lbl_extract_output_note)
        layout.addLayout(extract_cta_row)

        mergesplit_card = LameFrame(card_spec)
        m_outer = QVBoxLayout(mergesplit_card)
        m_outer.setContentsMargins(18, 16, 18, 16)
        m_outer.setSpacing(12)
        self.lbl_mergesplit_kicker = _make_kicker(t("mergesplit.kicker"))
        m_outer.addWidget(self.lbl_mergesplit_kicker)

        op_row = QHBoxLayout()
        op_row.setSpacing(10)
        self.lbl_mergesplit_op = QLabel(t("mergesplit.op_label"))
        self.lbl_mergesplit_op.setStyleSheet(field_style)
        op_row.addWidget(self.lbl_mergesplit_op)
        self.cb_mergesplit_op = LameComboBox()
        for op_key, op_code in (
            ("mergesplit.op_merge", "merge"),
            ("mergesplit.op_split", "split"),
        ):
            self.cb_mergesplit_op.addItem(t(op_key), op_code)
        self.cb_mergesplit_op.setFixedWidth(340)
        op_row.addWidget(self.cb_mergesplit_op)
        op_row.addStretch()
        m_outer.addLayout(op_row)

        self.mergesplit_rows: Dict[str, QWidget] = {}
        merge_row = QWidget()
        merge_layout = QHBoxLayout(merge_row)
        merge_layout.setContentsMargins(0, 0, 0, 0)
        merge_layout.setSpacing(10)
        self.lbl_mergesplit_second = QLabel(t("mergesplit.second_label"))
        self.lbl_mergesplit_second.setStyleSheet(field_style)
        merge_layout.addWidget(self.lbl_mergesplit_second)
        self.lbl_mergesplit_second_name = QLabel(t("mergesplit.no_second_file"))
        self.lbl_mergesplit_second_name.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_MUTED};"
        )
        merge_layout.addWidget(self.lbl_mergesplit_second_name)
        self.btn_choose_mergesplit = LameButton(t("mergesplit.btn_choose"))
        self.btn_choose_mergesplit.set_role("neutral")
        self.btn_choose_mergesplit.setProperty("class", "btn-sm")
        self.btn_choose_mergesplit.setFixedHeight(34)
        self.btn_choose_mergesplit.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_choose_mergesplit.clicked.connect(self._choose_mergesplit_second)
        merge_layout.addWidget(self.btn_choose_mergesplit)
        merge_layout.addStretch()
        self.mergesplit_rows["merge"] = merge_row
        m_outer.addWidget(merge_row)

        split_box = QWidget()
        split_layout = QVBoxLayout(split_box)
        split_layout.setContentsMargins(0, 0, 0, 0)
        split_layout.setSpacing(12)
        split_mode_row = QHBoxLayout()
        split_mode_row.setSpacing(10)
        self.lbl_mergesplit_split_mode = QLabel(t("mergesplit.split_mode_label"))
        self.lbl_mergesplit_split_mode.setStyleSheet(field_style)
        split_mode_row.addWidget(self.lbl_mergesplit_split_mode)
        self.cb_mergesplit_split_mode = LameComboBox()
        for by_key, by_code in (
            ("mergesplit.by_time", "time"),
            ("mergesplit.by_count", "count"),
        ):
            self.cb_mergesplit_split_mode.addItem(t(by_key), by_code)
        self.cb_mergesplit_split_mode.setFixedWidth(340)
        split_mode_row.addWidget(self.cb_mergesplit_split_mode)
        split_mode_row.addStretch()
        split_layout.addLayout(split_mode_row)
        self.mergesplit_split_rows: Dict[str, QWidget] = {}
        for by_code, label_key, example in (
            ("time", "mergesplit.time_label", "00:01:30.000"),
            ("count", "mergesplit.count_label", "120"),
        ):
            by_row = QWidget()
            by_layout = QHBoxLayout(by_row)
            by_layout.setContentsMargins(0, 0, 0, 0)
            by_layout.setSpacing(10)
            by_label = QLabel(t(label_key))
            by_label.setStyleSheet(field_style)
            by_layout.addWidget(by_label)
            by_field = QLineEdit()
            by_field.setPlaceholderText(example)
            by_field.setFixedWidth(160)
            by_layout.addWidget(by_field)
            by_layout.addStretch()
            if by_code == "time":
                self.field_mergesplit_time = by_field
            else:
                self.field_mergesplit_count = by_field
            self.mergesplit_split_rows[by_code] = by_row
            split_layout.addWidget(by_row)
        self.mergesplit_rows["split"] = split_box
        m_outer.addWidget(split_box)
        layout.addWidget(mergesplit_card)

        mergesplit_cta_row = QHBoxLayout()
        mergesplit_cta_row.setSpacing(12)
        self.btn_run_mergesplit = LameButton(t("mergesplit.btn_merge"))
        self.btn_run_mergesplit.set_role("affirmative")
        self.btn_run_mergesplit.setProperty("class", "btn-lg")
        self.btn_run_mergesplit.setFixedHeight(44)
        self.btn_run_mergesplit.setIcon(
            Icons.get_icon(
                "convert",
                normal_color="#C4EEB2",
                active_color="#C4EEB2",
                size=15,
            )
        )
        self.btn_run_mergesplit.setIconSize(QSize(15, 15))
        self.btn_run_mergesplit.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_run_mergesplit.setEnabled(False)
        self.btn_run_mergesplit.clicked.connect(self._run_mergesplit)
        mergesplit_cta_row.addWidget(self.btn_run_mergesplit)
        mergesplit_cta_row.addStretch()
        self.lbl_mergesplit_output_note = QLabel("")
        self.lbl_mergesplit_output_note.setStyleSheet(
            "font-family: 'JetBrains Mono', 'Consolas', monospace;"
            f" font-size: 11.5px; color: {Styles.TEXT_MUTED};"
        )
        mergesplit_cta_row.addWidget(self.lbl_mergesplit_output_note)
        layout.addLayout(mergesplit_cta_row)
        self.cb_mergesplit_op.currentIndexChanged.connect(
            lambda _i: self._sync_mergesplit_mode()
        )
        self.cb_mergesplit_split_mode.currentIndexChanged.connect(
            lambda _i: self._sync_mergesplit_split_mode()
        )
        self._sync_mergesplit_mode()
        self._sync_mergesplit_split_mode()

        layout.addStretch()
        page_layout.addWidget(container)
        return page

    def _build_transcribe_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(34, 26, 34, 30)
        container = QWidget()
        container.setMaximumWidth(860)
        container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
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
        head_row.addWidget(
            self.lbl_transcribe_pill, alignment=Qt.AlignmentFlag.AlignTop
        )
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
        self.transcribe_waveform = WaveformView()
        self.wave_chamber = AcousticChamber(self.transcribe_waveform, glow_alpha=0.09)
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
        self._fill_transcribe_models()

        self.lbl_transcribe_lang = _field("transcribe.language")
        self.cb_transcribe_lang = LameComboBox()
        self.cb_transcribe_lang.addItem(t("home.lang_auto"), "auto")
        for lang in self.translation_service.SUPPORTED_LANGUAGES:
            self.cb_transcribe_lang.addItem(lang["name"], lang["code"])

        self.lbl_transcribe_format = _field("transcribe.format")
        self.cb_transcribe_format = LameComboBox()
        self.cb_transcribe_format.addItem(t("transcribe.fmt_srt_name"), "srt")
        self.cb_transcribe_format.addItem(t("transcribe.fmt_vtt_name"), "vtt")
        self.cb_transcribe_format.addItem(t("transcribe.fmt_ass_name"), "ass")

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
        self.btn_start_transcribe.setProperty("class", "btn-lg")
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

    def _fill_transcribe_models(self) -> None:
        self.cb_transcribe_model.clear()
        entries: Tuple[Tuple[str, str, str], ...] = (
            ("cohere-transcribe-2-nano", "transcribe.model_cohere", "481 MB"),
        )
        for code, name_key, tag in entries:
            self.cb_transcribe_model.addItem(t(name_key), code)
            self.cb_transcribe_model.setItemData(
                self.cb_transcribe_model.count() - 1, tag, Qt.ItemDataRole.UserRole + 1
            )

    def _sync_transcribe_combo_tags(self) -> None:
        model_tag = self.cb_transcribe_model.currentData(Qt.ItemDataRole.UserRole + 1)
        self.cb_transcribe_model.set_code_tag(model_tag or "")
        self.cb_transcribe_lang.set_code_tag(
            self.cb_transcribe_lang.currentData() or ""
        )
        fmt = self.cb_transcribe_format.currentData() or "srt"
        self.cb_transcribe_format.set_code_tag(f".{fmt}")
        device = self.cb_transcribe_device.currentData() or "auto"
        self.cb_transcribe_device.set_status_dot(True)
        device_name = {
            "auto": t("transcribe.device_auto"),
            "cpu": "CPU",
            "cuda": "CUDA",
        }[device]
        self.lbl_transcribe_pill.setText(
            f"{t('transcribe.pill_local')} · {device_name}"
        )

    def _refresh_transcribe_availability(self) -> None:
        # Cohere availability is a platform check, cheap enough to run inline.
        try:
            self.transcription_service.check_available("cohere")
            available = True
        except Exception:  # noqa: BLE001
            available = False
        self._on_transcribe_availability(available)

    def _on_transcribe_availability(self, available: bool) -> None:
        if available:
            # The header pill already says it; the loose line only speaks
            # when the provider is missing (critic M2 on 06-3).
            self.lbl_transcribe_avail.setText("")
            self.lbl_transcribe_avail.hide()
            self.btn_start_transcribe.setEnabled(True)
        else:
            self.lbl_transcribe_avail.setText(
                t(
                    "transcribe.cohere_avail_missing",
                    "Cohere is not available on this platform.",
                )
            )
            self.lbl_transcribe_avail.show()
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
            self.transcribe_waveform.set_media_loaded(True)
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
        provider = "cohere"
        try:
            self.transcription_service.check_available(provider)
        except TranscriptionError as exc:
            self._refresh_transcribe_availability()
            ThemedMessageBox.warning(
                self,
                t("transcribe.unavailable_title", "Transcription unavailable"),
                str(exc),
            )
            return
        model = self.cb_transcribe_model.currentData() or "cohere-transcribe-2-nano"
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
            provider=provider,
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
        if step_name == "backend_diverged" and isinstance(payload, dict):
            modal.update_step(
                0,
                done=False,
                text_override=t(
                    "transcribe.backend_diverged",
                    "Warning: recognition switched to {backend} "
                    "(probe declared {probe_backend})",
                    backend=str(payload.get("backend", "")),
                    probe_backend=str(payload.get("probe_backend", "")),
                ),
            )
            return
        if step_name == "language_oscillation" and isinstance(payload, dict):
            modal.update_step(
                0,
                done=False,
                text_override=t(
                    "transcribe.language_oscillation",
                    "Warning: the audio switches language {switches} "
                    "times; short inserts in another language may be missed",
                    switches=str(payload.get("language_switches", "")),
                ),
            )
            return
        if step_name == "hotwords" and isinstance(payload, dict):
            modal.update_step(
                0,
                done=False,
                text_override=t(
                    "transcribe.hotwords_applied",
                    "Hot words: {count} corrections applied",
                    count=str(payload.get("fires", "")),
                ),
            )
            return
        if step_name == "backend" and isinstance(payload, dict):
            modal.update_step(
                0,
                done=False,
                text_override=t(
                    "transcribe.backend_info",
                    "Recognition backend: {backend}",
                    backend=str(payload.get("backend", "")),
                ),
            )
            return
        if step_name == "downloading" and isinstance(payload, dict):
            pct = payload.get("pct")
            if isinstance(pct, int):
                item_key = (
                    "transcribe.download_model"
                    if payload.get("item") == "model"
                    else "transcribe.download_runtime"
                )
                modal.update_step(
                    0,
                    done=False,
                    text_override=t(
                        "transcribe.downloading",
                        "Downloading {item}… {pct}%",
                        item=t(item_key),
                        pct=pct,
                    ),
                )
                modal.set_progress(pct / 100)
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
        output_format = str(self.cb_transcribe_format.currentData() or "srt")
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
        page_layout.setContentsMargins(34, 26, 34, 30)
        container = QWidget()
        container.setMaximumWidth(860)
        container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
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
        head_text = QVBoxLayout()
        head_text.setSpacing(4)
        head_text.addWidget(self.lbl_pipeline_title)
        head_text.addWidget(self.lbl_pipeline_sub)
        head_row = QHBoxLayout()
        head_row.addLayout(head_text, stretch=1)
        self.lbl_pipeline_pill = LamePill("", "affirmative")
        head_row.addWidget(self.lbl_pipeline_pill, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head_row)

        # The toggles exist before the ribbon: the ribbon reads their state.
        self.toggle_pipeline_clean = ModernToggle(checked=True)
        self.toggle_pipeline_translate = ModernToggle(checked=False)
        self.toggle_pipeline_qa = ModernToggle(checked=True)
        self.toggle_pipeline_strict = ModernToggle(checked=False)
        self.toggle_pipeline_burn = ModernToggle(checked=False)

        ribbon = LameFrame(card_spec)
        ribbon_layout = FlowLayout(ribbon, spacing=5)
        ribbon_layout.setContentsMargins(10, 12, 10, 12)
        ribbon_defs: list[tuple[str, Optional[ModernToggle], str]] = [
            ("pipeline.step_transcribe", None, "affirmative"),
            ("pipeline.step_clean", self.toggle_pipeline_clean, ""),
            ("pipeline.step_analytics", None, "ok"),
            ("pipeline.step_qa", self.toggle_pipeline_qa, ""),
            ("pipeline.step_translate", self.toggle_pipeline_translate, ""),
            ("pipeline.step_final_qa", self.toggle_pipeline_strict, ""),
            ("pipeline.step_export", None, "ok"),
            ("pipeline.burn", self.toggle_pipeline_burn, ""),
        ]
        self._ribbon_entries: list[
            tuple[LamePill, str, Optional[ModernToggle], str]
        ] = []
        for position, (key, toggle, always_kind) in enumerate(ribbon_defs):
            pill = LamePill("", always_kind or "neutral")
            self._ribbon_entries.append((pill, key, toggle, always_kind))
            pair = QWidget()
            pair_layout = QHBoxLayout(pair)
            pair_layout.setContentsMargins(0, 0, 0, 0)
            pair_layout.setSpacing(5)
            pair_layout.addWidget(pill)
            if position < len(ribbon_defs) - 1:
                arrow = QLabel("→")
                arrow.setStyleSheet(f"font-size: 12px; color: {Styles.TEXT_FAINT};")
                pair_layout.addWidget(arrow)
            ribbon_layout.addWidget(pair)
            if toggle is not None:
                toggle.toggled.connect(
                    lambda _checked=False: self._refresh_pipeline_ribbon()
                )
        layout.addWidget(ribbon)

        file_card = LameFrame(container_spec)
        f_layout = QHBoxLayout(file_card)
        f_layout.setContentsMargins(16, 14, 16, 14)
        f_layout.setSpacing(14)
        f_layout.addWidget(
            _IconTile("video", Styles.PRIMARY, size=40, fill="#1E262B", icon_size=19)
        )
        file_texts = QVBoxLayout()
        file_texts.setSpacing(2)
        self.lbl_pipeline_file = QLabel(t("pipeline.no_file"))
        self.lbl_pipeline_file.setStyleSheet(
            f"font-size: 13.5px; font-weight: 600; color: {Styles.TEXT};"
        )
        self.lbl_pipeline_file_meta = QLabel("")
        self.lbl_pipeline_file_meta.setStyleSheet(
            "font-family: 'JetBrains Mono'; font-size: 11.5px;"
            f" color: {Styles.TEXT_MUTED};"
        )
        file_texts.addWidget(self.lbl_pipeline_file)
        file_texts.addWidget(self.lbl_pipeline_file_meta)
        f_layout.addLayout(file_texts, stretch=1)
        self.btn_choose_pipeline = LameButton(t("pipeline.btn_choose"))
        self.btn_choose_pipeline.set_role("neutral")
        self.btn_choose_pipeline.setProperty("class", "btn-sm")
        self.btn_choose_pipeline.setFixedHeight(34)
        self.btn_choose_pipeline.setIcon(
            Icons.get_icon(
                "folder",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
                size=14,
            )
        )
        self.btn_choose_pipeline.clicked.connect(self._choose_pipeline_file)
        f_layout.addWidget(self.btn_choose_pipeline)
        layout.addWidget(file_card)

        opts_card = LameFrame(card_spec)
        o_layout = QVBoxLayout(opts_card)
        o_layout.setContentsMargins(20, 16, 20, 16)
        o_layout.setSpacing(12)
        self.lbl_pipeline_kicker_models = _make_kicker(t("pipeline.kicker_models"))
        o_layout.addWidget(self.lbl_pipeline_kicker_models)
        field_style = (
            f"font-size: 11.5px; font-weight: 600; color: {Styles.FIELD_LABEL_DARK};"
        )

        def field_group(label: QLabel, combo: LameComboBox) -> QWidget:
            group = QWidget()
            group_layout = QVBoxLayout(group)
            group_layout.setContentsMargins(0, 0, 0, 0)
            group_layout.setSpacing(6)
            label.setStyleSheet(field_style)
            group_layout.addWidget(label)
            group_layout.addWidget(combo)
            return group

        self.lbl_pipeline_model = QLabel(t("pipeline.model"))
        self.cb_pipeline_model = LameComboBox()
        self._fill_pipeline_models()
        self.lbl_pipeline_lang = QLabel(t("pipeline.language"))
        self.cb_pipeline_lang = LameComboBox()
        self.cb_pipeline_lang.addItem(t("home.lang_auto"), "auto")
        for lang in self.translation_service.SUPPORTED_LANGUAGES:
            self.cb_pipeline_lang.addItem(lang["name"], lang["code"])
        self.lbl_pipeline_target = QLabel(t("pipeline.target"))
        self.cb_pipeline_target = LameComboBox()
        for lang in self.translation_service.SUPPORTED_LANGUAGES:
            self.cb_pipeline_target.addItem(lang["name"], lang["code"])
        self.cb_pipeline_target.setCurrentIndex(self.cb_pipeline_target.findData("en"))
        self.lbl_pipeline_provider = QLabel(t("pipeline.provider"))

        self.cb_pipeline_provider = LameComboBox()
        self.cb_pipeline_provider.set_status_dot(True)
        for name_key, code in [
            ("pipeline.provider_marian", "marian"),
            ("pipeline.provider_google", "google"),
            ("pipeline.provider_deepl", "deepl"),
            ("pipeline.provider_openai", "openai"),
            ("pipeline.provider_ollama", "ollama"),
            ("pipeline.provider_llm", "llm"),
        ]:
            self.cb_pipeline_provider.addItem(t(name_key), code)
        self.lbl_pipeline_format = QLabel(t("pipeline.format"))
        self.cb_pipeline_format = LameComboBox()
        self.cb_pipeline_format.addItem(t("transcribe.fmt_srt_name"), "srt")
        self.cb_pipeline_format.addItem(t("transcribe.fmt_vtt_name"), "vtt")
        self.cb_pipeline_format.addItem(t("transcribe.fmt_ass_name"), "ass")
        grid_top = QGridLayout()
        grid_top.setHorizontalSpacing(14)
        grid_top.setVerticalSpacing(10)
        grid_top.addWidget(
            field_group(self.lbl_pipeline_model, self.cb_pipeline_model), 0, 0
        )
        grid_top.addWidget(
            field_group(self.lbl_pipeline_lang, self.cb_pipeline_lang), 0, 1
        )
        grid_top.addWidget(
            field_group(self.lbl_pipeline_target, self.cb_pipeline_target), 0, 2
        )
        o_layout.addLayout(grid_top)
        grid_bottom = QGridLayout()
        grid_bottom.setHorizontalSpacing(14)
        grid_bottom.addWidget(
            field_group(self.lbl_pipeline_provider, self.cb_pipeline_provider), 0, 0
        )
        grid_bottom.addWidget(
            field_group(self.lbl_pipeline_format, self.cb_pipeline_format), 0, 1
        )
        o_layout.addLayout(grid_bottom)
        for combo in (
            self.cb_pipeline_model,
            self.cb_pipeline_format,
            self.cb_pipeline_lang,
            self.cb_pipeline_target,
        ):
            combo.currentIndexChanged.connect(
                lambda _index=0: self._sync_pipeline_combo_tags()
            )
        self._sync_pipeline_combo_tags()
        layout.addWidget(opts_card)

        self.lbl_pipeline_kicker_stages = _make_kicker(t("pipeline.kicker_stages"))
        layout.addWidget(self.lbl_pipeline_kicker_stages)
        self.card_pipeline_clean = OptionCard(
            t("pipeline.clean"), t("pipeline.clean_desc"), self.toggle_pipeline_clean
        )
        self.card_pipeline_qa = OptionCard(
            t("pipeline.qa"), t("pipeline.qa_desc"), self.toggle_pipeline_qa
        )
        self.card_pipeline_translate = OptionCard(
            t("pipeline.translate"),
            t("pipeline.translate_desc"),
            self.toggle_pipeline_translate,
        )
        self.card_pipeline_strict = OptionCard(
            t("pipeline.strict"),
            t("pipeline.strict_desc"),
            self.toggle_pipeline_strict,
        )
        self.card_pipeline_burn = OptionCard(
            t("pipeline.burn"), t("pipeline.burn_desc"), self.toggle_pipeline_burn
        )
        stages_grid = QGridLayout()
        stages_grid.setHorizontalSpacing(12)
        stages_grid.setVerticalSpacing(12)
        stages_grid.addWidget(self.card_pipeline_clean, 0, 0)
        stages_grid.addWidget(self.card_pipeline_qa, 0, 1)
        stages_grid.addWidget(self.card_pipeline_translate, 1, 0)
        stages_grid.addWidget(self.card_pipeline_strict, 1, 1)
        layout.addLayout(stages_grid)
        layout.addWidget(self.card_pipeline_burn)
        self.btn_choose_video_out = LameButton(t("pipeline.btn_video_out"))
        self.btn_choose_video_out.set_role("neutral")
        self.btn_choose_video_out.setProperty("class", "btn-sm")
        self.btn_choose_video_out.setFixedHeight(34)
        self.btn_choose_video_out.clicked.connect(self._choose_pipeline_video_out)
        layout.addWidget(
            self.btn_choose_video_out, alignment=Qt.AlignmentFlag.AlignLeft
        )

        self.btn_start_pipeline = LameButton(t("pipeline.btn_start"))
        self.btn_start_pipeline.set_role("affirmative")
        self.btn_start_pipeline.setProperty("class", "btn-lg")
        self.btn_start_pipeline.setFixedHeight(44)
        self.btn_start_pipeline.setIcon(
            Icons.get_icon(
                "pipeline", normal_color="#C4EEB2", active_color="#C4EEB2", size=15
            )
        )
        self.btn_start_pipeline.clicked.connect(self._start_pipeline)
        pipeline_cta_row = QHBoxLayout()
        pipeline_cta_row.addWidget(self.btn_start_pipeline)
        pipeline_cta_row.addStretch()
        self.lbl_pipeline_cta_note = QLabel(t("pipeline.cta_note"))
        self.lbl_pipeline_cta_note.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_FAINT};"
        )
        pipeline_cta_row.addWidget(self.lbl_pipeline_cta_note)
        layout.addLayout(pipeline_cta_row)
        self._refresh_pipeline_ribbon()

        layout.addStretch()
        page_layout.addWidget(container)
        return page

    def _refresh_pipeline_ribbon(self) -> None:
        """Sync the stage ribbon and header pill with the stage toggles."""
        active = 0
        for position, (pill, key, toggle, always_kind) in enumerate(
            self._ribbon_entries
        ):
            label = t(key)
            if toggle is None:
                pill.set_kind(always_kind)
                pill.setText(f"{position + 1}. {label}")
                active += 1
            elif toggle.isChecked():
                pill.set_kind("affirmative")
                pill.setText(f"{position + 1}. {label}")
                active += 1
            else:
                pill.set_kind("neutral")
                pill.setText(f"{position + 1}. {label} ({t('pipeline.stage_off')})")
        self.lbl_pipeline_pill.setText(
            t("pipeline.pill_stages", active=active, total=len(self._ribbon_entries))
        )
        self.lbl_pipeline_pill.set_kind("affirmative")
        for toggle, card in (
            (self.toggle_pipeline_clean, self.card_pipeline_clean),
            (self.toggle_pipeline_qa, self.card_pipeline_qa),
            (self.toggle_pipeline_translate, self.card_pipeline_translate),
            (self.toggle_pipeline_strict, self.card_pipeline_strict),
            (self.toggle_pipeline_burn, self.card_pipeline_burn),
        ):
            card.set_dimmed(not toggle.isChecked())

    def _fill_pipeline_models(self) -> None:
        self.cb_pipeline_model.clear()
        model_names = [
            ("transcribe.model_cohere", "cohere-transcribe-2-nano", "481 MB"),
        ]
        for name_key, code, tag in model_names:
            self.cb_pipeline_model.addItem(t(name_key), code)
            self.cb_pipeline_model.setItemData(
                self.cb_pipeline_model.count() - 1, tag, Qt.ItemDataRole.UserRole + 1
            )
        self.cb_pipeline_model.setCurrentIndex(
            self.cb_pipeline_model.findData("cohere-transcribe-2-nano")
        )

    def _sync_pipeline_combo_tags(self) -> None:
        """Show the selected model size and format extension as code tags."""
        model = self.cb_pipeline_model
        tag = model.itemData(model.currentIndex(), Qt.ItemDataRole.UserRole + 1)
        model.set_code_tag(str(tag or ""))
        fmt = self.cb_pipeline_format
        fmt.set_code_tag(f".{fmt.currentData() or 'srt'}")
        for combo in (self.cb_pipeline_lang, self.cb_pipeline_target):
            combo.set_code_tag(str(combo.currentData() or ""))

    def _choose_pipeline_file(self) -> None:
        chosen = ask_open_file(
            self,
            t("pipeline.choose_title", "Choose audio, video or subtitle"),
            self._pipeline_media_filter(),
        )
        if chosen:
            self.pipeline_input_path = chosen
            self.lbl_pipeline_file.setText(os.path.basename(chosen))
            ext = os.path.splitext(chosen)[1].lstrip(".").upper()
            size_mb = os.path.getsize(chosen) / (1024 * 1024)
            self.lbl_pipeline_file_meta.setText(f"{ext} · {size_mb:.1f} MB")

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
        output_format = str(self.cb_pipeline_format.currentData() or "srt")
        try:
            config = PipelineConfig(
                input_media=self.pipeline_input_path,
                transcription_provider="cohere",
                transcription_model=str(
                    self.cb_pipeline_model.currentData() or "cohere-transcribe-2-nano"
                ),
                transcription_language=self.cb_pipeline_lang.currentData() or "auto",
                clean_enabled=self.toggle_pipeline_clean.isChecked(),
                qa_enabled=self.toggle_pipeline_qa.isChecked(),
                qa_strict=self.toggle_pipeline_strict.isChecked(),
                translation_enabled=do_translate,
                target_language=target,
                provider=str(self.cb_pipeline_provider.currentData() or "marian"),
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
                elif payload.get("language_oscillation"):
                    text = (
                        f"{stage_name} ({payload['language_switches']} "
                        "language switches)"
                    )
                elif payload.get("backend_diverged"):
                    text = (
                        f"{stage_name} ({payload['backend']}, "
                        f"probe: {payload['probe_backend']})"
                    )
                elif payload.get("backend"):
                    text = f"{stage_name} ({payload['backend']})"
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
        content_after = (result.analytics_after or {}).get("content", {})
        quality_after = (result.analytics_after or {}).get("quality", {})
        span_ms = max(1, int(timing_after.get("total_duration_ms", 0)))
        sum_cue_ms = int(timing_after.get("sum_cue_duration_ms", 0))
        pipe_metrics = result.translation_metrics
        pipe_fallbacks = 0
        if pipe_metrics is not None and pipe_metrics.fallback_used:
            pipe_fallbacks = max(1, len(pipe_metrics.providers_used or []) - 1)
        self._set_completed_qa(
            int(qa_after.get("error_count", 0)),
            int(qa_after.get("warning_count", 0)),
            float(timing_after.get("max_cps", 0.0)),
            int(timing_after.get("overlapping_subtitles", 0)),
            avg_cps=float(timing_after.get("average_cps", 0.0)),
            cps_violations=int(timing_after.get("cps_violations", 0)),
            max_chars=int(content_after.get("max_characters_per_subtitle", 0)),
            line_violations=int(quality_after.get("line_length_violations", 0)),
            total_words=int(content_after.get("total_words", 0)),
            avg_cue_s=sum_cue_ms / 1000 / max(1, int(cues or 0)),
            coverage=100.0 * sum_cue_ms / span_ms,
            min_gap_ms=int(timing_after.get("min_gap_ms", 0)),
            tags_valid=float(quality_after.get("tags_valid_percent", 100.0)),
            tags_issues=int(quality_after.get("tags_invalid_cues", 0)),
            fallbacks=pipe_fallbacks,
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
        page_layout.setContentsMargins(34, 26, 34, 30)
        container = QWidget()
        container.setMaximumWidth(16777215)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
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
        head_text = QVBoxLayout()
        head_text.setSpacing(4)
        head_text.addWidget(self.lbl_batch_title)
        head_text.addWidget(self.lbl_batch_sub)
        head_row = QHBoxLayout()
        head_row.addLayout(head_text, stretch=1)
        self.lbl_batch_pill = LamePill("", "info")
        head_row.addWidget(self.lbl_batch_pill, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head_row)

        toolbar = LameFrame(card_spec)
        btn_layout = QHBoxLayout(toolbar)
        btn_layout.setContentsMargins(14, 10, 14, 10)
        btn_layout.setSpacing(8)
        self.btn_add_batch = LameButton(t("batch.btn_add"))
        self.btn_add_batch.set_role("neutral")
        self.btn_add_batch.setProperty("class", "btn-sm")
        self.btn_add_batch.setFixedHeight(34)
        self.btn_add_batch.setIcon(
            Icons.get_icon(
                "plus",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
                size=14,
            )
        )
        self.btn_add_batch.clicked.connect(self._add_batch_files)

        self.btn_clear_batch = LameButton(t("batch.btn_clear"))
        self.btn_clear_batch.set_role("neutral")
        self.btn_clear_batch.setProperty("class", "btn-sm")
        self.btn_clear_batch.setFixedHeight(34)
        self.btn_clear_batch.setIcon(
            Icons.get_icon(
                "trash",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
                size=14,
            )
        )
        self.btn_clear_batch.clicked.connect(self._clear_batch_table)

        self.btn_cancel_batch = LameButton(t("batch.btn_cancel"))
        self.btn_cancel_batch.set_role("danger")
        self.btn_cancel_batch.setProperty("class", "btn-sm")
        self.btn_cancel_batch.setFixedHeight(34)
        self.btn_cancel_batch.setIcon(
            Icons.get_icon(
                "stop", normal_color="#F4948C", active_color="#F4948C", size=13
            )
        )
        self.btn_cancel_batch.setEnabled(False)
        self.btn_cancel_batch.clicked.connect(self.cancel_batch)

        self.btn_start_batch = LameButton(t("batch.btn_start"))
        self.btn_start_batch.set_role("affirmative")
        self.btn_start_batch.setProperty("class", "btn-sm")
        self.btn_start_batch.setFixedHeight(34)
        self.btn_start_batch.setIcon(
            Icons.get_icon(
                "play", normal_color="#C4EEB2", active_color="#C4EEB2", size=13
            )
        )
        self.btn_start_batch.clicked.connect(self._run_batch_processing)

        btn_layout.addWidget(self.btn_add_batch)
        btn_layout.addWidget(self.btn_clear_batch)
        btn_layout.addStretch()
        btn_layout.addWidget(self.btn_cancel_batch)
        btn_layout.addWidget(self.btn_start_batch)
        layout.addWidget(toolbar)

        table_shell = LameFrame(card_spec)
        shell_layout = QVBoxLayout(table_shell)
        shell_layout.setContentsMargins(1, 1, 1, 1)
        self.batch_table = QTableWidget()
        self.batch_table.setColumnCount(4)
        self.batch_table.setHorizontalHeaderLabels(
            [
                t("batch.col_file").upper(),
                t("batch.col_size").upper(),
                t("batch.col_format").upper(),
                t("batch.col_status").upper(),
            ]
        )
        batch_header = self.batch_table.horizontalHeader()
        if batch_header is not None:
            batch_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        _left_align_header(self.batch_table)
        batch_vheader = self.batch_table.verticalHeader()
        if batch_vheader is not None:
            batch_vheader.setVisible(False)
        self.batch_table.setShowGrid(False)
        self.batch_table.setItemDelegate(RowBorderDelegate(self.batch_table))
        self.batch_table.setStyleSheet(
            "QTableWidget { background: transparent; border: none; }"
        )
        self.batch_table.setMinimumHeight(240)
        shell_layout.addWidget(self.batch_table)
        self.batch_empty_hint_frame = LameFrame(
            lambda dark: LameSpec(
                12,
                3.7,
                "#151B20" if dark else "#EBF1EC",
                ("#222B30", "#222B30", "#222B30")
                if dark
                else ("#DCE5DF", "#DCE5DF", "#DCE5DF"),
            )
        )
        hint_layout = QHBoxLayout(self.batch_empty_hint_frame)
        hint_layout.setContentsMargins(12, 10, 12, 10)
        hint_layout.setSpacing(10)
        hint_icon = QLabel()
        hint_icon.setPixmap(Icons.get_pixmap("upload", color=Styles.ACCENT, size=15))
        self.batch_hint_icon = hint_icon
        hint_layout.addWidget(hint_icon)
        self.lbl_batch_empty_hint = QLabel(t("batch.empty_hint_drag"))
        self.lbl_batch_empty_hint.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_MUTED};"
        )
        hint_layout.addWidget(self.lbl_batch_empty_hint)
        hint_layout.addStretch()
        self.lbl_batch_empty_rules = QLabel(t("batch.empty_hint_rules"))
        self.lbl_batch_empty_rules.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_MUTED};"
        )
        hint_layout.addWidget(self.lbl_batch_empty_rules)
        shell_layout.addWidget(self.batch_empty_hint_frame)
        layout.addWidget(table_shell)
        self._batch_done_count = 0
        self._refresh_batch_pill()

        layout.addStretch()
        page_layout.addWidget(container)
        return page

    def _refresh_batch_pill(self) -> None:
        """Update the Batch header pill with done/total and total size."""
        total_bytes = 0
        for row in range(self.batch_table.rowCount()):
            item = self.batch_table.item(row, 0)
            if item is not None:
                total_bytes += int(item.data(Qt.ItemDataRole.UserRole) or 0)
        if total_bytes >= 1024 * 1024:
            size = f"{total_bytes / (1024 * 1024):.1f} MB"
        else:
            size = f"{total_bytes / 1024:.1f} KB"
        self.lbl_batch_pill.setText(
            t(
                "batch.pill_progress",
                done=self._batch_done_count,
                total=self.batch_table.rowCount(),
                size=size,
            )
        )
        self.lbl_batch_pill.set_kind("info")
        hint = getattr(self, "lbl_batch_empty_hint", None)
        if hint is not None:
            frame = getattr(self, "batch_empty_hint_frame", None)
            if frame is not None:
                frame.setVisible(self.batch_table.rowCount() == 0)
            hint.setText(t("batch.empty_hint_drag"))
            rules = getattr(self, "lbl_batch_empty_rules", None)
            if rules is not None:
                rules.setText(t("batch.empty_hint_rules"))

    def _select_deepl_plan(self, pro: bool) -> None:
        """Check one DeepL plan card and refresh the endpoint chrome."""
        self.rb_deepl_pro.setChecked(pro)
        self.rb_deepl_free.setChecked(not pro)
        self._refresh_deepl_chrome()

    def _refresh_deepl_chrome(self) -> None:
        """Sync the DeepL status pill and endpoint line with the form."""
        configured = bool(self.txt_deepl_key.text().strip())
        self.lbl_deepl_status.setText(
            t(
                "settings.status_configured"
                if configured
                else "settings.status_not_configured"
            )
        )
        self.lbl_deepl_status.set_kind("ok" if configured else "neutral")
        self.lbl_deepl_endpoint.setText(
            "api.deepl.com" if self.rb_deepl_pro.isChecked() else "api-free.deepl.com"
        )

    def _make_api_key_toggle(self, field: QLineEdit) -> QPushButton:
        """Create the show/hide toggle paired with an API key field."""
        button = QPushButton()
        button.setFixedSize(28, 28)
        button.setStyleSheet("background: transparent; border: none; padding: 0;")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(
            lambda _checked=False, f=field, b=button: self._toggle_api_key_visibility(
                f, b
            )
        )
        self._sync_api_key_toggle(button, field)
        return button

    @staticmethod
    def _make_key_field(field: QLineEdit, toggle: QPushButton) -> LameFrame:
        """Wrap a key field and its eye toggle in one Lamé input surface."""
        frame = LameFrame(input_spec)
        frame.setFixedHeight(40)
        frame_layout = QHBoxLayout(frame)
        frame_layout.setContentsMargins(12, 0, 6, 0)
        frame_layout.setSpacing(6)
        field.setStyleSheet("background: transparent; border: none;")
        frame_layout.addWidget(field, stretch=1)
        frame_layout.addWidget(toggle)
        return frame

    def _sync_api_key_toggle(self, button: QPushButton, field: QLineEdit) -> None:
        """Sync a toggle's icon and label with the field's echo mode."""
        is_hidden = field.echoMode() == QLineEdit.EchoMode.Password
        icon_name = "eye" if is_hidden else "eye_off"
        label = t("settings.show_api_key" if is_hidden else "settings.hide_api_key")
        eye_color = "#A8B8B2" if Styles.is_dark() else "#465750"
        button.setIcon(
            Icons.get_icon(
                icon_name,
                normal_color=eye_color,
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
        page_layout.setContentsMargins(34, 26, 34, 30)
        container = QWidget()
        container.setMaximumWidth(860)
        container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(18)

        self.lbl_settings_title = QLabel(t("settings.title"))
        self.lbl_settings_title.setStyleSheet(
            f"font-family: 'Syne'; font-size: 26px; font-weight: 700; color: {Styles.TEXT};"
        )
        self.lbl_settings_sub = QLabel(t("settings.subtitle"))
        self.lbl_settings_sub.setStyleSheet(
            f"font-size: 13px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_settings_sub.setWordWrap(True)
        head_text = QVBoxLayout()
        head_text.setSpacing(4)
        head_text.addWidget(self.lbl_settings_title)
        head_text.addWidget(self.lbl_settings_sub)
        head_row = QHBoxLayout()
        head_row.addLayout(head_text, stretch=1)
        self.lbl_settings_pill = LamePill(t("settings.pill_local"), "neutral")
        head_row.addWidget(self.lbl_settings_pill, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head_row)

        lang_card = LameFrame(card_spec)
        l_layout = QVBoxLayout(lang_card)
        l_layout.setContentsMargins(20, 16, 20, 16)
        l_layout.setSpacing(12)

        self.lbl_appearance_title = _make_kicker(t("settings.kicker_appearance_lang"))
        l_layout.addWidget(self.lbl_appearance_title)
        field_style = (
            f"font-size: 11.5px; font-weight: 600; color: {Styles.FIELD_LABEL_DARK};"
        )

        theme_group = QWidget()
        theme_layout = QVBoxLayout(theme_group)
        theme_layout.setContentsMargins(0, 0, 0, 0)
        theme_layout.setSpacing(6)
        self.lbl_theme_label = QLabel(t("settings.theme_label"))
        self.lbl_theme_label.setStyleSheet(field_style)
        theme_layout.addWidget(self.lbl_theme_label)
        theme_row = QHBoxLayout()
        theme_row.setSpacing(8)
        self.btn_theme_dark = SelectableOption("moon", t("settings.theme_dark"))
        self.btn_theme_light = SelectableOption("sun", t("settings.theme_light"))
        self.btn_theme_auto = SelectableOption("refresh", t("settings.theme_auto"))
        for mode, btn in (
            ("dark", self.btn_theme_dark),
            ("light", self.btn_theme_light),
            ("auto", self.btn_theme_auto),
        ):
            btn.clicked.connect(lambda m=mode: self._set_theme_mode(m))
            theme_row.addWidget(btn, stretch=1)
        self.btn_theme_dark.setChecked(True)
        theme_layout.addLayout(theme_row)

        lang_group = QWidget()
        lang_layout = QVBoxLayout(lang_group)
        lang_layout.setContentsMargins(0, 0, 0, 0)
        lang_layout.setSpacing(6)
        lang_label_row = QHBoxLayout()
        self.lbl_lang_card_title = QLabel(t("settings.lang_card_title"))
        self.lbl_lang_card_title.setStyleSheet(field_style)
        self.lbl_lang_card_title.setWordWrap(True)
        lang_label_row.addWidget(self.lbl_lang_card_title)
        lang_label_row.addStretch()
        # Clarifies which language is effectively active when "Auto" is selected.
        self.lbl_lang_effective = QLabel()
        self.lbl_lang_effective.setStyleSheet(
            f"font-size: 11.5px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_lang_effective.setWordWrap(True)
        self.lbl_lang_effective.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        lang_layout.addLayout(lang_label_row)
        self.cb_settings_lang = LameComboBox()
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
        self.cb_settings_lang.set_code_tag(str(cfg_lang))
        self.cb_settings_lang.set_leading_icon("globe")
        lang_layout.addWidget(self.cb_settings_lang)

        settings_grid = QGridLayout()
        settings_grid.setHorizontalSpacing(18)
        settings_grid.addWidget(theme_group, 0, 0)
        settings_grid.addWidget(lang_group, 0, 1)
        l_layout.addLayout(settings_grid)
        l_layout.addWidget(self.lbl_lang_effective)
        layout.addWidget(lang_card)

        deepl_card = LameFrame(card_spec)
        d_layout = QVBoxLayout(deepl_card)
        d_layout.setContentsMargins(20, 16, 20, 16)
        d_layout.setSpacing(12)

        deepl_head = QHBoxLayout()
        self.lbl_deepl_title = _make_kicker(t("settings.kicker_deepl"))
        deepl_head.addWidget(self.lbl_deepl_title)
        deepl_head.addStretch()
        self.lbl_deepl_status = LamePill("", "neutral")
        deepl_head.addWidget(self.lbl_deepl_status)
        d_layout.addLayout(deepl_head)
        self.lbl_deepl_desc = QLabel(t("settings.deepl_desc"))
        self.lbl_deepl_desc.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_deepl_desc.setWordWrap(True)
        d_layout.addWidget(self.lbl_deepl_desc)

        self.lbl_deepl_key_label = QLabel(t("settings.field_api_key"))
        self.lbl_deepl_key_label.setStyleSheet(field_style)
        d_layout.addWidget(self.lbl_deepl_key_label)
        self.txt_deepl_key = QLineEdit()
        self.txt_deepl_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.txt_deepl_key.setPlaceholderText(t("settings.deepl_placeholder"))
        self.btn_toggle_deepl_key = self._make_api_key_toggle(self.txt_deepl_key)
        d_layout.addWidget(
            self._make_key_field(self.txt_deepl_key, self.btn_toggle_deepl_key)
        )

        self.lbl_deepl_plan_label = QLabel(t("settings.field_plan"))
        self.lbl_deepl_plan_label.setStyleSheet(field_style)
        d_layout.addWidget(self.lbl_deepl_plan_label)
        type_layout = QHBoxLayout()
        type_layout.setSpacing(8)
        self.rb_deepl_free = SelectableOption(
            "globe",
            t("settings.deepl_free"),
            "api-free.deepl.com \u00b7 500k chars/mo",
        )
        self.rb_deepl_pro = SelectableOption(
            "shield",
            t("settings.deepl_pro"),
            "api.deepl.com \u00b7 Unlimited usage",
        )
        self.rb_deepl_free.setChecked(True)
        type_layout.addWidget(self.rb_deepl_free, stretch=1)
        type_layout.addWidget(self.rb_deepl_pro, stretch=1)
        d_layout.addLayout(type_layout)
        self.lbl_deepl_endpoint = QLabel("api-free.deepl.com")
        self.lbl_deepl_endpoint.setStyleSheet(
            "font-family: 'JetBrains Mono'; font-size: 11px;"
            f" color: {Styles.TEXT_FAINT};"
        )
        d_layout.addWidget(self.lbl_deepl_endpoint)
        self.lbl_deepl_endpoint.hide()
        self.rb_deepl_free.clicked.connect(lambda: self._select_deepl_plan(False))
        self.rb_deepl_pro.clicked.connect(lambda: self._select_deepl_plan(True))
        self.txt_deepl_key.textChanged.connect(
            lambda _text="": self._refresh_deepl_chrome()
        )

        layout.addWidget(deepl_card)

        openai_card = LameFrame(card_spec)
        o_layout = QVBoxLayout(openai_card)
        o_layout.setContentsMargins(20, 16, 20, 16)
        o_layout.setSpacing(12)

        self.lbl_openai_title = _make_kicker(t("settings.kicker_openai"))
        o_layout.addWidget(self.lbl_openai_title)

        self.lbl_openai_key_label = QLabel(t("settings.field_api_key"))
        self.lbl_openai_key_label.setStyleSheet(field_style)
        o_layout.addWidget(self.lbl_openai_key_label)
        self.txt_openai_key = QLineEdit()
        self.txt_openai_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.txt_openai_key.setPlaceholderText(t("settings.openai_key_placeholder"))
        self.btn_toggle_openai_key = self._make_api_key_toggle(self.txt_openai_key)
        o_layout.addWidget(
            self._make_key_field(self.txt_openai_key, self.btn_toggle_openai_key)
        )

        url_group = QWidget()
        url_layout = QVBoxLayout(url_group)
        url_layout.setContentsMargins(0, 0, 0, 0)
        url_layout.setSpacing(6)
        self.lbl_openai_url_label = QLabel(t("settings.field_url"))
        self.lbl_openai_url_label.setStyleSheet(field_style)
        url_layout.addWidget(self.lbl_openai_url_label)
        self.txt_openai_url = LameLineEdit()
        self.txt_openai_url.setPlaceholderText(t("settings.openai_url_placeholder"))
        self.txt_openai_url.setFixedHeight(40)
        url_layout.addWidget(self.txt_openai_url)

        model_group = QWidget()
        model_layout = QVBoxLayout(model_group)
        model_layout.setContentsMargins(0, 0, 0, 0)
        model_layout.setSpacing(6)
        self.lbl_openai_model_label = QLabel(t("settings.field_model"))
        self.lbl_openai_model_label.setStyleSheet(field_style)
        model_layout.addWidget(self.lbl_openai_model_label)
        self.txt_openai_model = LameLineEdit()
        self.txt_openai_model.setPlaceholderText(t("settings.openai_model_placeholder"))
        self.txt_openai_model.setFixedHeight(40)
        model_layout.addWidget(self.txt_openai_model)

        openai_grid = QGridLayout()
        openai_grid.setHorizontalSpacing(18)
        openai_grid.addWidget(url_group, 0, 0)
        openai_grid.addWidget(model_group, 0, 1)
        o_layout.addLayout(openai_grid)

        layout.addWidget(openai_card)

        marian_card = LameFrame(card_spec)
        m_layout = QVBoxLayout(marian_card)
        m_layout.setContentsMargins(20, 16, 20, 16)
        m_layout.setSpacing(12)

        self.lbl_marian_title = _make_kicker(t("settings.kicker_marian"))
        m_layout.addWidget(self.lbl_marian_title)
        self.lbl_marian_desc = QLabel(t("settings.marian_desc"))
        self.lbl_marian_desc.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_marian_desc.setWordWrap(True)
        m_layout.addWidget(self.lbl_marian_desc)

        self.lbl_marian_unit_label = QLabel(t("settings.marian_unit_label"))
        self.lbl_marian_unit_label.setStyleSheet(field_style)
        m_layout.addWidget(self.lbl_marian_unit_label)
        self.cb_marian_unit = LameComboBox()
        for unit_size in (1, 2, 3):
            self.cb_marian_unit.addItem(
                t(f"settings.marian_unit_{unit_size}"), unit_size
            )
        m_layout.addWidget(self.cb_marian_unit)

        polish_toggle_row = QHBoxLayout()
        self.lbl_polish_enabled = QLabel(t("settings.polish_enabled"))
        self.lbl_polish_enabled.setStyleSheet(field_style)
        polish_toggle_row.addWidget(self.lbl_polish_enabled)
        polish_toggle_row.addStretch()
        self.toggle_polish = ModernToggle(checked=False)
        polish_toggle_row.addWidget(self.toggle_polish)
        m_layout.addLayout(polish_toggle_row)
        self.lbl_polish_desc = QLabel(t("settings.polish_desc"))
        self.lbl_polish_desc.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_polish_desc.setWordWrap(True)
        m_layout.addWidget(self.lbl_polish_desc)

        layout.addWidget(marian_card)

        hotwords_card = LameFrame(card_spec)
        h_layout = QVBoxLayout(hotwords_card)
        h_layout.setContentsMargins(20, 16, 20, 16)
        h_layout.setSpacing(12)

        self.lbl_hotwords_title = _make_kicker(t("settings.kicker_hotwords"))
        h_layout.addWidget(self.lbl_hotwords_title)
        self.lbl_hotwords_desc = QLabel(t("settings.hotwords_desc"))
        self.lbl_hotwords_desc.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_hotwords_desc.setWordWrap(True)
        h_layout.addWidget(self.lbl_hotwords_desc)

        hotwords_toggle_row = QHBoxLayout()
        self.lbl_hotwords_enabled = QLabel(t("settings.hotwords_enabled"))
        self.lbl_hotwords_enabled.setStyleSheet(field_style)
        hotwords_toggle_row.addWidget(self.lbl_hotwords_enabled)
        hotwords_toggle_row.addStretch()
        self.toggle_hotwords = ModernToggle(checked=True)
        hotwords_toggle_row.addWidget(self.toggle_hotwords)
        h_layout.addLayout(hotwords_toggle_row)

        self.lbl_hotwords_domains = QLabel(t("settings.hotwords_domains"))
        self.lbl_hotwords_domains.setStyleSheet(field_style)
        h_layout.addWidget(self.lbl_hotwords_domains)
        self.txt_hotword_domains = LameLineEdit()
        self.txt_hotword_domains.setPlaceholderText(
            t("settings.hotwords_domains_placeholder")
        )
        self.txt_hotword_domains.setFixedHeight(40)
        h_layout.addWidget(self.txt_hotword_domains)

        self.lbl_hotwords_entries = QLabel(t("settings.hotwords_entries"))
        self.lbl_hotwords_entries.setStyleSheet(field_style)
        h_layout.addWidget(self.lbl_hotwords_entries)
        self.lst_hotword_entries = QListWidget()
        self.lst_hotword_entries.setFixedHeight(104)
        h_layout.addWidget(self.lst_hotword_entries)

        hotword_form = QHBoxLayout()
        hotword_form.setSpacing(8)
        self.cb_hotword_lang = LameComboBox()
        self.cb_hotword_lang.addItem("Español", "es")
        self.cb_hotword_lang.addItem("English", "en")
        hotword_form.addWidget(self.cb_hotword_lang)
        self.txt_hotword_wrong = LameLineEdit()
        self.txt_hotword_wrong.setPlaceholderText(t("settings.hotwords_wrong"))
        hotword_form.addWidget(self.txt_hotword_wrong, stretch=1)
        self.txt_hotword_right = LameLineEdit()
        self.txt_hotword_right.setPlaceholderText(t("settings.hotwords_right"))
        hotword_form.addWidget(self.txt_hotword_right, stretch=1)
        self.txt_hotword_domain = LameLineEdit()
        self.txt_hotword_domain.setPlaceholderText(t("settings.hotwords_domain"))
        hotword_form.addWidget(self.txt_hotword_domain, stretch=1)
        h_layout.addLayout(hotword_form)

        hotword_buttons = QHBoxLayout()
        hotword_buttons.setSpacing(8)
        self.btn_hotword_add = LameButton(t("settings.hotwords_add"))
        self.btn_hotword_add.clicked.connect(self._add_hotword_entry)
        hotword_buttons.addWidget(self.btn_hotword_add)
        self.btn_hotword_remove = LameButton(t("settings.hotwords_remove"))
        self.btn_hotword_remove.clicked.connect(self._remove_hotword_entry)
        hotword_buttons.addWidget(self.btn_hotword_remove)
        hotword_buttons.addStretch()
        h_layout.addLayout(hotword_buttons)
        self.lbl_hotwords_hint = QLabel(t("settings.hotwords_hint"))
        self.lbl_hotwords_hint.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_hotwords_hint.setWordWrap(True)
        h_layout.addWidget(self.lbl_hotwords_hint)

        layout.addWidget(hotwords_card)

        save_row = QHBoxLayout()
        save_row.setSpacing(14)
        self.btn_save_settings = LameButton(t("settings.btn_save"))
        self.btn_save_settings.set_role("affirmative")
        self.btn_save_settings.setProperty("class", "btn-lg")
        self.btn_save_settings.setFixedHeight(44)
        self.btn_save_settings.setIcon(
            Icons.get_icon(
                "save", normal_color="#C4EEB2", active_color="#C4EEB2", size=15
            )
        )
        self.btn_save_settings.clicked.connect(self._save_settings)
        save_row.addWidget(self.btn_save_settings)
        self.lbl_save_hint = QLabel(t("settings.save_hint"))
        self.lbl_save_hint.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_save_hint.setWordWrap(True)
        save_row.addWidget(self.lbl_save_hint, stretch=1)
        layout.addLayout(save_row)
        self._refresh_deepl_chrome()

        layout.addStretch()
        page_layout.addWidget(container)
        return page

    def _build_completed_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(34, 26, 34, 30)
        container = QWidget()
        container.setMaximumWidth(860)
        container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(22)

        banner = LameFrame(confirm_spec)
        header_layout = QHBoxLayout(banner)
        header_layout.setContentsMargins(20, 18, 20, 18)
        header_layout.setSpacing(16)
        header_layout.addWidget(
            _IconTile("check", "#C4EEB2", size=48, fill="#224434", icon_size=24)
        )
        text_layout = QVBoxLayout()
        text_layout.setSpacing(3)
        self.lbl_completed_title = QLabel(t("completed.title"))
        self.lbl_completed_title.setStyleSheet(
            f"font-family: 'Syne'; font-size: 23px; font-weight: 700; color: {Styles.TEXT};"
        )
        self.lbl_completed_sub = QLabel(t("completed.subtitle"))
        self.lbl_completed_sub.setStyleSheet(
            "font-family: 'JetBrains Mono'; font-size: 11.5px;"
            f" color: {Styles.TEXT_MUTED};"
        )
        self.lbl_completed_sub.setWordWrap(True)
        text_layout.addWidget(self.lbl_completed_title)
        text_layout.addWidget(self.lbl_completed_sub)
        header_layout.addLayout(text_layout, stretch=1)
        self.lbl_completed_fallbacks = LamePill(
            t("completed.pill_fallbacks", count=0), "affirmative"
        )
        header_layout.addWidget(
            self.lbl_completed_fallbacks, alignment=Qt.AlignmentFlag.AlignTop
        )
        layout.addWidget(banner)

        cards_layout = QHBoxLayout()
        cards_layout.setSpacing(14)
        self.card_lines = MetricCard("file", "0", t("completed.card_lines"))
        self.card_deleted = MetricCard(
            "clean", "0", t("completed.card_deleted"), value_color=Styles.INFO
        )
        self.card_time = MetricCard(
            "clock", "00:00", t("completed.card_time"), value_color=Styles.ACCENT
        )
        for card, hint_key in (
            (self.card_lines, "completed.card_lines_hint"),
            (self.card_deleted, "completed.card_deleted_hint"),
            (self.card_time, "completed.card_time_hint"),
        ):
            card.set_hint(t(hint_key))
            cards_layout.addWidget(card)
        layout.addLayout(cards_layout)

        qa_card = LameFrame(card_spec)
        qa_layout = QVBoxLayout(qa_card)
        qa_layout.setContentsMargins(20, 16, 20, 16)
        qa_layout.setSpacing(12)
        qa_head = QHBoxLayout()
        self.lbl_completed_qa_title = _make_kicker(t("completed.qa_title"))
        qa_head.addWidget(self.lbl_completed_qa_title)
        qa_head.addStretch()
        self.lbl_qa_score = LamePill("", "ok")
        qa_head.addWidget(self.lbl_qa_score)
        self.pill_qa_errors = LamePill("", "ok")
        qa_head.addWidget(self.pill_qa_errors)
        qa_layout.addLayout(qa_head)

        self._qa_captions: list[tuple[QLabel, str]] = []

        def qa_mini(
            label_key: str,
        ) -> tuple[QLabel, LamePill]:
            mini = LameFrame(container_spec)
            mini_layout = QVBoxLayout(mini)
            mini_layout.setContentsMargins(14, 12, 14, 12)
            mini_layout.setSpacing(5)
            caption = QLabel(t(label_key))
            self._qa_captions.append((caption, label_key))
            caption.setStyleSheet(
                f"font-size: 11.5px; font-weight: 600; color: {Styles.TEXT_MUTED};"
            )
            value = QLabel("—")
            value.setStyleSheet(
                f"font-size: 16px; font-weight: 700; color: {Styles.TEXT};"
            )
            pill = LamePill("", "neutral")
            mini_layout.addWidget(caption)
            mini_layout.addWidget(value)
            mini_layout.addWidget(pill, alignment=Qt.AlignmentFlag.AlignLeft)
            qa_grid.addWidget(mini, 0, qa_grid.count())
            return value, pill

        qa_grid = QGridLayout()
        qa_grid.setHorizontalSpacing(12)
        qa_grid.setVerticalSpacing(12)
        self.lbl_qa_reading_value, self.pill_qa_warnings = qa_mini(
            "completed.metric_reading"
        )
        self.lbl_qa_lines_value, self.pill_qa_lines = qa_mini(
            "completed.metric_line_length"
        )
        self.lbl_qa_overlaps_value, self.pill_qa_overlaps = qa_mini(
            "completed.metric_overlaps"
        )
        self.lbl_qa_tags_value, self.pill_qa_tags = qa_mini("completed.metric_tags")
        qa_layout.addLayout(qa_grid)

        band = LameFrame(well_spec)
        band_layout = QHBoxLayout(band)
        band_layout.setContentsMargins(16, 12, 16, 12)
        band_layout.setSpacing(10)
        self._band_stats: list[tuple[QLabel, QLabel, str]] = []
        for band_key in (
            "completed.band_avg_duration",
            "completed.band_words",
            "completed.band_coverage",
            "completed.band_min_gap",
        ):
            stat = QWidget()
            stat_layout = QVBoxLayout(stat)
            stat_layout.setContentsMargins(0, 0, 0, 0)
            stat_layout.setSpacing(1)
            stat_value = QLabel("—")
            stat_value.setStyleSheet(
                "font-family: 'JetBrains Mono'; font-size: 14px;"
                f" font-weight: 700; color: {Styles.TEXT};"
            )
            stat_label = QLabel(t(band_key))
            stat_label.setStyleSheet(f"font-size: 10.5px; color: {Styles.TEXT_FAINT};")
            stat_layout.addWidget(stat_value)
            stat_layout.addWidget(stat_label)
            band_layout.addWidget(stat, stretch=1)
            self._band_stats.append((stat_value, stat_label, band_key))
        qa_layout.addWidget(band)

        self.lbl_repair_title = _make_kicker(t("repair.findings_title"))
        qa_layout.addWidget(self.lbl_repair_title)
        self.qa_findings_box = QWidget()
        self.qa_findings_layout = QVBoxLayout(self.qa_findings_box)
        self.qa_findings_layout.setContentsMargins(0, 0, 0, 0)
        self.qa_findings_layout.setSpacing(6)
        qa_layout.addWidget(self.qa_findings_box)
        repair_row = QHBoxLayout()
        self.btn_repair_all = LameButton(t("repair.btn_all"))
        self.btn_repair_all.set_role("primary")
        self.btn_repair_all.setProperty("class", "btn-sm")
        self.btn_repair_all.setEnabled(False)
        self.btn_repair_all.clicked.connect(self._on_repair_all_clicked)
        repair_row.addWidget(self.btn_repair_all)
        repair_row.addStretch()
        qa_layout.addLayout(repair_row)
        self.lbl_repair_status = QLabel("")
        self.lbl_repair_status.setStyleSheet(
            f"font-size: 11.5px; color: {Styles.TEXT_FAINT};"
        )
        self.lbl_repair_status.setWordWrap(True)
        qa_layout.addWidget(self.lbl_repair_status)
        layout.addWidget(qa_card)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.btn_to_preview = LameButton(t("completed.btn_to_preview"))
        self.btn_to_preview.set_role("affirmative")
        self.btn_to_preview.setFixedHeight(40)
        self.btn_to_preview.setIcon(
            Icons.get_icon(
                "studio", normal_color="#C4EEB2", active_color="#C4EEB2", size=15
            )
        )
        self.btn_to_preview.clicked.connect(lambda: self._switch_page(1))

        self.btn_open_file = LameButton(t("completed.btn_open_file"))
        self.btn_open_file.set_role("neutral")
        self.btn_open_file.setFixedHeight(40)
        self.btn_open_file.setIcon(
            Icons.get_icon(
                "file-text",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
                size=15,
            )
        )
        self.btn_open_file.clicked.connect(self._open_saved_file)

        self.btn_open_folder = LameButton(t("completed.btn_open_folder"))
        self.btn_open_folder.set_role("neutral")
        self.btn_open_folder.setFixedHeight(40)
        self.btn_open_folder.setIcon(
            Icons.get_icon(
                "folder",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
                size=15,
            )
        )
        self.btn_open_folder.clicked.connect(self._open_output_folder)

        btn_row.addWidget(self.btn_to_preview)
        btn_row.addWidget(self.btn_open_file)
        btn_row.addWidget(self.btn_open_folder)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        summary_card = LameFrame(card_spec)
        s_layout = QVBoxLayout(summary_card)
        s_layout.setContentsMargins(20, 16, 20, 16)
        s_layout.setSpacing(8)

        self.lbl_summary_head = _make_kicker(t("completed.summary_title"))
        s_layout.addWidget(self.lbl_summary_head)

        self.lbl_sum1 = QLabel(t("completed.sum1"))
        self.lbl_sum2 = QLabel(t("completed.sum2"))
        self.lbl_sum3 = QLabel(t("completed.sum3"))
        for lbl in [self.lbl_sum1, self.lbl_sum2, self.lbl_sum3]:
            lbl.setStyleSheet(
                f"font-size: 12.5px; color: {Styles.TEXT_SUBTLE}; font-weight: 500;"
            )
            sum_row = QHBoxLayout()
            sum_row.setSpacing(8)
            check_icon = QLabel()
            check_icon.setPixmap(
                Icons.get_pixmap("check", color=Styles.PRIMARY, size=13)
            )
            sum_row.addWidget(check_icon)
            sum_row.addWidget(lbl)
            sum_row.addStretch()
            s_layout.addLayout(sum_row)

        layout.addWidget(summary_card)
        layout.addStretch()
        self._set_completed_qa(0, 0, 0.0, 0)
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
        self.btn_run_retime.setEnabled(True)
        self.btn_run_mergesplit.setEnabled(True)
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
        for (ext_widget, desc_widget), frame, check_widget, code in zip(
            self.convert_matrix_cards,
            self.convert_matrix_frames,
            self.convert_matrix_checks,
            ("srt", "vtt", "ass", "txt"),
            strict=True,
        ):
            check_widget.setVisible(code == target)
            if code == target:
                frame.set_spec_fn(
                    lambda d: (
                        button_spec("affirmative", d, "normal")
                        if d
                        else LameSpec(16, 3.7, "#D7ECDF", ("#B9D2C2",) * 3)
                    )
                )
                ext_css = (
                    "font-family: 'JetBrains Mono', 'Consolas', monospace;"
                    " font-size: 12px; font-weight: 700;"
                    f" color: {'#C4EEB2' if dark else '#153827'};"
                )
                desc_css = (
                    f"font-size: 11px; color: {'#C4EEB2' if dark else '#153827'};"
                )
            else:
                frame.set_spec_fn(container_spec)
                ext_css = (
                    "font-family: 'JetBrains Mono', 'Consolas', monospace;"
                    f" font-size: 12px; font-weight: 700; color: {Styles.TEXT};"
                )
                desc_css = f"font-size: 11px; color: {Styles.TEXT_MUTED};"
            # Keep the retint source in sync: retranslate reapplies it and
            # would otherwise restore the build-time (inactive) colours.
            ext_widget.setStyleSheet(ext_css)
            ext_widget.setProperty("_theme_source_style", ext_css)
            desc_widget.setStyleSheet(desc_css)
            desc_widget.setProperty("_theme_source_style", desc_css)
            frame.update()
        if not path:
            self.lbl_convert_pill.setText(t("pipeline.no_file"))
            self.lbl_convert_pill.set_kind("neutral")
            self.lbl_convert_pill.show()
            self.lbl_convert_output_note.setText(
                t("convert.output_note", name=f"*_processed.{target}")
            )
            return
        source = os.path.splitext(path)[1].lstrip(".").upper()
        self.lbl_convert_pill.setText(
            t("convert.pill_ready", source=source, target=target.upper())
        )
        self.lbl_convert_pill.set_kind("info")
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
        self,
        errors: int,
        warnings: int,
        max_cps: float,
        overlaps: int,
        *,
        avg_cps: float = 0.0,
        cps_violations: int = 0,
        max_chars: int = 0,
        line_violations: int = 0,
        total_words: int = 0,
        avg_cue_s: float = 0.0,
        coverage: float = 0.0,
        min_gap_ms: int = 0,
        tags_valid: float = 100.0,
        tags_issues: int = 0,
        fallbacks: int = 0,
    ) -> None:
        self._completed_qa = (errors, warnings, max_cps, overlaps)
        self._completed_qa_extra = {
            "avg_cps": avg_cps,
            "cps_violations": cps_violations,
            "max_chars": max_chars,
            "line_violations": line_violations,
            "total_words": total_words,
            "avg_cue_s": avg_cue_s,
            "coverage": coverage,
            "min_gap_ms": min_gap_ms,
            "tags_valid": tags_valid,
            "tags_issues": tags_issues,
            "fallbacks": fallbacks,
        }
        score = max(0, 100 - 10 * errors - 2 * warnings)
        verdict = t("completed.qa_passed" if errors == 0 else "completed.qa_failed")
        self.lbl_qa_score.setText(f"{verdict} · {score} / 100")
        self.lbl_qa_score.set_kind("ok" if errors == 0 else "err")
        self.lbl_completed_fallbacks.setText(
            t("completed.pill_fallbacks", count=fallbacks)
        )
        self.lbl_qa_reading_value.setText(f"{avg_cps:.1f} CPS")
        if cps_violations:
            self.pill_qa_warnings.setText(
                t("completed.qa_cps_over", count=cps_violations)
            )
            self.pill_qa_warnings.set_kind("warn")
        else:
            self.pill_qa_warnings.setText(t("completed.qa_pass"))
            self.pill_qa_warnings.set_kind("ok")
        self.pill_qa_errors.setText(t("completed.qa_errors", count=errors))
        self.pill_qa_errors.set_kind("err" if errors else "ok")
        self.lbl_qa_tags_value.setText(
            t("completed.qa_tags_value", pct=f"{tags_valid:.0f}")
        )
        self.pill_qa_tags.setText(
            t("completed.qa_issues", count=tags_issues)
            if tags_issues
            else t("completed.qa_pass")
        )
        self.pill_qa_tags.set_kind("warn" if tags_issues else "ok")
        self.lbl_qa_overlaps_value.setText(
            t("completed.qa_overlaps_value", count=overlaps)
        )
        self.pill_qa_overlaps.setText(
            t("completed.qa_issues", count=overlaps)
            if overlaps
            else t("completed.qa_pass")
        )
        self.pill_qa_overlaps.set_kind("warn" if overlaps else "ok")
        self.lbl_qa_lines_value.setText(t("completed.qa_chars_max", count=max_chars))
        self.pill_qa_lines.setText(
            t("completed.qa_issues", count=line_violations)
            if line_violations
            else t("completed.qa_pass")
        )
        self.pill_qa_lines.set_kind("warn" if line_violations else "ok")
        gap_text = (
            f"{min_gap_ms} ms" if min_gap_ms < 1000 else f"{min_gap_ms / 1000:.1f} s"
        )
        band_values = [
            f"{avg_cue_s:.1f} s",
            str(total_words),
            f"{coverage:.0f} %",
            gap_text,
        ]
        for (stat_value, _stat_label, _key), text in zip(
            self._band_stats, band_values, strict=True
        ):
            stat_value.setText(text)
        self._refresh_qa_findings()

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
        metrics = result.translation_metrics
        fallbacks = 0
        if metrics is not None and metrics.fallback_used:
            used = metrics.providers_used or []
            fallbacks = max(1, len(used) - 1)
        cue_count = max(1, analytics.content.subtitle_count)
        span_ms = max(1, analytics.timing.total_duration_ms)
        self._set_completed_qa(
            analytics.quality.errors,
            analytics.quality.warnings,
            analytics.timing.max_cps,
            analytics.timing.overlapping_subtitles,
            avg_cps=analytics.timing.average_cps,
            cps_violations=analytics.timing.cps_violations,
            max_chars=analytics.content.max_characters_per_subtitle,
            line_violations=analytics.quality.line_length_violations,
            total_words=analytics.content.total_words,
            avg_cue_s=analytics.timing.sum_cue_duration_ms / 1000 / cue_count,
            coverage=100.0 * analytics.timing.sum_cue_duration_ms / span_ms,
            min_gap_ms=analytics.timing.min_gap_ms,
            tags_valid=analytics.quality.tags_valid_percent,
            tags_issues=analytics.quality.tags_invalid_cues,
            fallbacks=fallbacks,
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

    def _sync_retime_mode(self) -> None:
        mode = str(self.cb_retime_mode.currentData() or "fps")
        for code, row in self.retime_rows.items():
            row.setVisible(code == mode)

    def _run_retiming(self) -> None:
        if self._heavy_worker_running():
            return
        if not self.current_subtitle_path or not os.path.exists(
            self.current_subtitle_path
        ):
            ThemedMessageBox.warning(
                self, t("alert.file_req_title"), t("alert.file_req_desc")
            )
            return
        mode = str(self.cb_retime_mode.currentData() or "fps")
        shift_ms = 0
        scale_factor: Optional[Fraction] = None
        try:
            if mode == "shift":
                shift_ms = int(self.retime_fields["shift_ms"].text().strip())
            elif mode == "scale":
                scale_factor = parse_scale_factor(self.retime_fields["scale"].text())
            else:
                scale_factor = fps_conversion_factor(
                    self.retime_fields["fps_from"].text(),
                    self.retime_fields["fps_to"].text(),
                )
        except ValueError:
            ThemedMessageBox.warning(
                self, t("retime.invalid_title"), t("retime.invalid_desc")
            )
            return
        if shift_ms == 0 and (scale_factor is None or scale_factor == 1):
            ThemedMessageBox.warning(
                self, t("retime.invalid_title"), t("retime.invalid_desc")
            )
            return

        # Same feedback as the other heavy flows: modal, steps, cancel.
        self.modal = ProgressModal(self)
        self.modal.cancelled.connect(self._cancel_worker)
        self.modal.show()

        self.worker = ProcessWorker(
            service=self.subtitle_service,
            file_path=self.current_subtitle_path,
            do_clean=False,
            shift_ms=shift_ms,
            scale_factor=scale_factor,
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

        self._io_worker: Union[
            FormatConversionWorker,
            SubtitleLoadWorker,
            EmbeddedExtractWorker,
            EmbeddedProbeWorker,
            MergeSplitWorker,
        ] = FormatConversionWorker(
            service=self.subtitle_service,
            file_path=self.current_subtitle_path,
            target_format=tgt_fmt,
            out_path=out_path,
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

    def _extract_media_filter(self) -> str:
        from ..services.transcription_service import VIDEO_EXTENSIONS

        patterns = " ".join(f"*{ext}" for ext in sorted(VIDEO_EXTENSIONS))
        return (
            f"{t('extract.media_filter', patterns=patterns)};;{t('dialog.all_files')}"
        )

    def _choose_extract_file(self) -> None:
        path = ask_open_file(
            self, t("extract.choose_title"), self._extract_media_filter()
        )
        if not path:
            return
        self.extract_media_path = path
        self.lbl_extract_file.setText(os.path.basename(path))
        ext = os.path.splitext(path)[1].lstrip(".").upper()
        size_mb = os.path.getsize(path) / (1024 * 1024)
        self.lbl_extract_file_meta.setText(f"{ext} · {size_mb:.1f} MB")
        self._probe_extract_file()

    def _probe_extract_file(self) -> None:
        self.extract_probe = None
        self.cb_extract_track.clear()
        self.cb_extract_track.setEnabled(False)
        self.btn_run_extract.setEnabled(False)
        self.lbl_extract_image_note.hide()
        self.lbl_extract_output_note.setText("")
        if not self.extract_media_path:
            return
        self._io_worker = EmbeddedProbeWorker(
            self.embedded_service, self.extract_media_path
        )
        self._io_worker.completed.connect(self._on_extract_probed)
        self._io_worker.failed.connect(self._on_extract_probe_failed)
        self._io_worker.start()

    def _on_extract_probe_failed(self, exc: Exception) -> None:
        ThemedMessageBox.warning(
            self, t("extract.error_title"), self._extract_error_text(exc)
        )

    def _on_extract_probed(self, probe: EmbeddedProbe) -> None:
        self.extract_probe = probe
        if not probe.tracks:
            ThemedMessageBox.warning(
                self, t("extract.no_tracks_title"), t("extract.no_tracks_desc")
            )
            return
        for track in probe.text_tracks:
            self.cb_extract_track.addItem(track.describe(), track.stream_index)
        default = probe.default_text_track()
        if default is not None:
            index = self.cb_extract_track.findData(default.stream_index)
            if index >= 0:
                self.cb_extract_track.setCurrentIndex(index)
        self.cb_extract_track.setEnabled(len(probe.text_tracks) > 1)
        self.btn_run_extract.setEnabled(bool(probe.text_tracks))
        notes = []
        if probe.image_tracks:
            names = ", ".join(track.describe() for track in probe.image_tracks)
            notes.append(t("extract.image_note", tracks=names))
        if probe.unsupported_tracks:
            names = ", ".join(track.describe() for track in probe.unsupported_tracks)
            notes.append(t("extract.unsupported_note", tracks=names))
        if notes:
            self.lbl_extract_image_note.setText("\n".join(notes))
            self.lbl_extract_image_note.show()
        if not probe.text_tracks:
            descs = []
            if probe.image_tracks:
                descs.append(t("extract.image_only_desc"))
            if probe.unsupported_tracks:
                descs.append(t("extract.unsupported_only_desc"))
            ThemedMessageBox.warning(
                self, t("extract.no_tracks_title"), " ".join(descs)
            )

    def _run_extract(self) -> None:
        if self._heavy_worker_running():
            return
        if not self.extract_media_path or self.extract_probe is None:
            ThemedMessageBox.warning(
                self, t("alert.file_req_title"), t("extract.file_req_desc")
            )
            return
        track: Optional[EmbeddedTrack] = None
        stream_index = self.cb_extract_track.currentData()
        if stream_index is not None:
            for candidate in self.extract_probe.text_tracks:
                if candidate.stream_index == stream_index:
                    track = candidate
                    break
        output_format = str(self.cb_extract_format.currentData() or "") or None
        self._io_worker = EmbeddedExtractWorker(
            self.embedded_service,
            self.extract_media_path,
            track,
            output_format,
        )
        self._io_worker.completed.connect(self._on_extract_completed)
        self._io_worker.failed.connect(self._on_extract_failed)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self._io_worker.start()

    def _on_extract_completed(self, result: ExtractionResult) -> None:
        QApplication.restoreOverrideCursor()
        self.saved_output_path = result.output_path
        self.lbl_extract_output_note.setText(
            t("extract.output_note", name=os.path.basename(result.output_path))
        )
        success_key = (
            "extract.success_desc" if result.lossless else "extract.success_converted"
        )
        ThemedMessageBox.information(
            self,
            t("extract.success_title"),
            t(success_key, path=result.output_path),
        )

    def _on_extract_failed(self, exc: Exception) -> None:
        QApplication.restoreOverrideCursor()
        ThemedMessageBox.critical(
            self,
            t("extract.error_title"),
            self._extract_error_text(exc),
        )

    @staticmethod
    def _extract_error_text(exc: Exception) -> str:
        if isinstance(exc, EmbeddedSubtitleError):
            if exc.error_type == "ffmpeg_unavailable":
                return t("extract.no_ffmpeg_desc")
            if exc.error_type == "no_subtitle_tracks":
                return t("extract.no_tracks_desc")
            if exc.error_type == "no_text_tracks":
                return t("extract.no_text_desc")
        return t("extract.error_desc")

    def _sync_mergesplit_mode(self) -> None:
        mode = str(self.cb_mergesplit_op.currentData() or "merge")
        for code, row in self.mergesplit_rows.items():
            row.setVisible(code == mode)
        self.btn_run_mergesplit.setText(
            t("mergesplit.btn_merge" if mode == "merge" else "mergesplit.btn_split")
        )

    def _sync_mergesplit_split_mode(self) -> None:
        mode = str(self.cb_mergesplit_split_mode.currentData() or "time")
        for code, row in self.mergesplit_split_rows.items():
            row.setVisible(code == mode)

    def _choose_mergesplit_second(self) -> None:
        name_filter = f"{t('preview.sub_filter')};;{t('dialog.all_files')}"
        path = ask_open_file(self, t("mergesplit.choose_title"), name_filter)
        if path:
            self._set_mergesplit_second(path)

    def _set_mergesplit_second(self, path: str) -> None:
        self.mergesplit_second_path = path
        self.lbl_mergesplit_second_name.setText(os.path.basename(path))

    def _run_mergesplit(self) -> None:
        if self._heavy_worker_running():
            return
        if not self.current_subtitle_path or not os.path.exists(
            self.current_subtitle_path
        ):
            ThemedMessageBox.warning(
                self, t("alert.file_req_title"), t("mergesplit.file_req_desc")
            )
            return
        operation = str(self.cb_mergesplit_op.currentData() or "merge")
        at_ms: Optional[int] = None
        cue_count: Optional[int] = None
        if operation == "merge":
            if not self.mergesplit_second_path:
                ThemedMessageBox.warning(
                    self,
                    t("mergesplit.invalid_title"),
                    t("mergesplit.second_req_desc"),
                )
                return
            input_paths = [self.current_subtitle_path, self.mergesplit_second_path]
        else:
            input_paths = [self.current_subtitle_path]
            by = str(self.cb_mergesplit_split_mode.currentData() or "time")
            try:
                if by == "time":
                    at_ms = parse_split_time(self.field_mergesplit_time.text())
                else:
                    cue_count = int(self.field_mergesplit_count.text().strip())
            except ValueError:
                ThemedMessageBox.warning(
                    self,
                    t("mergesplit.invalid_title"),
                    t("mergesplit.invalid_desc"),
                )
                return
        self._io_worker = MergeSplitWorker(
            self.mergesplit_service,
            operation,
            input_paths,
            at_ms=at_ms,
            cue_count=cue_count,
        )
        self._io_worker.completed.connect(self._on_mergesplit_completed)
        self._io_worker.failed.connect(self._on_mergesplit_failed)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self._io_worker.start()

    def _on_mergesplit_completed(self, result: object) -> None:
        QApplication.restoreOverrideCursor()
        if isinstance(result, MergeResult):
            self.saved_output_path = result.output_path
            self.lbl_mergesplit_output_note.setText(
                t(
                    "mergesplit.output_note",
                    name=os.path.basename(result.output_path),
                )
            )
            ThemedMessageBox.information(
                self,
                t("mergesplit.success_title"),
                t("mergesplit.merged_desc", path=result.output_path)
                + self._mergesplit_dropped_suffix(result),
            )
            return
        split_result = cast(SplitResult, result)
        self.saved_output_path = split_result.part1_path
        self.lbl_mergesplit_output_note.setText(
            t(
                "mergesplit.split_output_note",
                name1=os.path.basename(split_result.part1_path),
                name2=os.path.basename(split_result.part2_path),
            )
        )
        ThemedMessageBox.information(
            self,
            t("mergesplit.success_title"),
            t(
                "mergesplit.split_desc",
                part1=split_result.part1_path,
                part2=split_result.part2_path,
            )
            + self._mergesplit_dropped_suffix(split_result),
        )

    @staticmethod
    def _mergesplit_dropped_suffix(
        result: Union[MergeResult, SplitResult],
    ) -> str:
        if not result.parse_issue_count:
            return ""
        return "\n" + t(
            "mergesplit.dropped_note",
            count=result.parse_issue_count,
            kinds=", ".join(result.parse_issue_kinds),
        )

    def _on_mergesplit_failed(self, exc: Exception) -> None:
        QApplication.restoreOverrideCursor()
        ThemedMessageBox.critical(
            self,
            t("mergesplit.error_title"),
            self._mergesplit_error_text(exc),
        )

    @staticmethod
    def _mergesplit_error_text(exc: Exception) -> str:
        if isinstance(exc, MergeSplitError):
            if exc.error_type == "mixed_formats":
                return t("mergesplit.mixed_desc")
            if exc.error_type == "unsupported_format":
                return t("mergesplit.unsupported_desc")
            if exc.error_type == "no_cues_found":
                return t("mergesplit.no_cues_desc")
            if exc.error_type == "cues_out_of_order":
                return t("mergesplit.out_of_order_desc")
            if exc.error_type == "invalid_split_count":
                return t("mergesplit.invalid_desc")
        return t("mergesplit.error_desc")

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

    def _refresh_qa_findings(self, report: Optional[QAReport] = None) -> None:
        """Feed the Completed QA findings section from the saved file."""
        if not hasattr(self, "qa_findings_layout"):
            return
        if report is None:
            path = self.saved_output_path
            if not path or not os.path.exists(path):
                self.qa_context_path = None
                self._clear_qa_findings()
                self.btn_repair_all.setEnabled(False)
                return
            try:
                report = self.subtitle_service.qa_file(path)
            except Exception:
                logger.exception("Could not analyze the completed file")
                self.qa_context_path = None
                self._clear_qa_findings()
                self.btn_repair_all.setEnabled(False)
                return
            self.qa_context_path = path
        self._qa_source_keys = self._source_keys_for(self.qa_context_path)
        self._build_qa_finding_rows(report)
        self.btn_repair_all.setEnabled(
            any(
                finding.rule in SAFE_RULES and finding.subtitle_index is not None
                for finding in report.findings
            )
        )

    def _source_keys_for(self, path: Optional[str]) -> set:
        """Source-level finding keys for a file, empty when unreadable."""
        if not path:
            return set()
        try:
            return self.qa_repair_service.source_finding_keys(path)
        except Exception:
            logger.exception("Could not classify the QA findings by level")
            return set()

    def _clear_qa_findings(self) -> None:
        while self.qa_findings_layout.count():
            child = self.qa_findings_layout.takeAt(0)
            if child is None:
                break
            widget = child.widget()
            if widget is not None:
                widget.deleteLater()

    def _build_qa_finding_rows(self, report: QAReport) -> None:
        self._clear_qa_findings()
        if not report.findings:
            clear = QLabel(t("repair.none"))
            clear.setStyleSheet(f"font-size: 11.5px; color: {Styles.TEXT_FAINT};")
            self.qa_findings_layout.addWidget(clear)
            return
        for finding in report.findings:
            self.qa_findings_layout.addWidget(self._qa_finding_row(finding))

    def _qa_finding_row(self, finding: QAFinding) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        kind = {"error": "err", "warning": "warn"}.get(finding.severity, "info")
        pill = LamePill(t(f"repair.severity_{finding.severity}"), kind)
        layout.addWidget(pill)
        if finding.subtitle_index is not None:
            cue_text = t("repair.cue", index=finding.subtitle_index)
        else:
            cue_text = t("repair.file_level")
        cue_label = QLabel(cue_text)
        cue_label.setStyleSheet(
            f"font-size: 11.5px; font-weight: 600; color: {Styles.TEXT_MUTED};"
        )
        layout.addWidget(cue_label)
        message = QLabel(finding.message)
        message.setWordWrap(True)
        message.setStyleSheet(f"font-size: 11.5px; color: {Styles.TEXT};")
        layout.addWidget(message, stretch=1)
        # Source-level findings never reach the cue model the repair works
        # on: they get their reason, not a button that cannot repair them.
        is_source = finding_key(finding) in getattr(self, "_qa_source_keys", set())
        if (
            finding.rule in SAFE_RULES
            and finding.subtitle_index is not None
            and not is_source
        ):
            button = LameButton(t("repair.btn_one"))
            button.set_role("neutral")
            button.setProperty("class", "btn-sm")
            rule = finding.rule
            index = finding.subtitle_index
            button.clicked.connect(
                lambda _checked=False, r=rule, i=index: self._on_repair_one_clicked(
                    r, i
                )
            )
            layout.addWidget(button)
        else:
            if is_source and finding.rule not in REPORT_ONLY_REASONS:
                reason_text = SOURCE_LEVEL_REASON
            else:
                reason_text = reason_for(finding)
            reason = QLabel(t(f"repair.reason.{reason_text}"))
            reason.setStyleSheet(f"font-size: 11.5px; color: {Styles.TEXT_FAINT};")
            layout.addWidget(reason)
        return row

    def _on_repair_all_clicked(self) -> None:
        self._start_qa_repair(None)

    def _on_repair_one_clicked(self, rule: str, index: int) -> None:
        self._start_qa_repair((rule, index))

    def _start_qa_repair(self, only_finding: Optional[Tuple[str, int]]) -> None:
        if not self.qa_context_path:
            return
        self._repair_worker = QARepairWorker(
            self.qa_repair_service, self.qa_context_path, only_finding
        )
        self._repair_worker.completed.connect(self._on_qa_repair_completed)
        self._repair_worker.failed.connect(self._on_qa_repair_failed)
        self.btn_repair_all.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self._repair_worker.start()

    def _on_qa_repair_completed(self, result: object) -> None:
        QApplication.restoreOverrideCursor()
        repair = cast(FileRepairResult, result)
        self.saved_output_path = repair.output_path
        self.qa_context_path = repair.output_path
        self._refresh_qa_findings(repair.report_after)
        errors = repair.report_after.error_count
        score = max(0, 100 - 10 * errors - 2 * repair.report_after.warning_count)
        verdict = t("completed.qa_passed" if errors == 0 else "completed.qa_failed")
        self.lbl_qa_score.setText(f"{verdict} · {score} / 100")
        self.lbl_qa_score.set_kind("ok" if errors == 0 else "err")
        self.pill_qa_errors.setText(t("completed.qa_errors", count=errors))
        self.pill_qa_errors.set_kind("err" if errors else "ok")
        if repair.actions:
            status = t(
                "repair.status_done",
                name=os.path.basename(repair.output_path),
                count=len(repair.actions),
            )
        else:
            status = t("repair.status_none")
        if repair.dropped_blocks:
            kinds = ", ".join(
                sorted({str(block["kind"]) for block in repair.dropped_blocks})
            )
            status += "\n" + t(
                "repair.dropped_note", count=len(repair.dropped_blocks), kinds=kinds
            )
        self.lbl_repair_status.setText(status)

    def _on_qa_repair_failed(self, exc: Exception) -> None:
        QApplication.restoreOverrideCursor()
        self._refresh_qa_findings()
        if isinstance(exc, SubtitleFileTooLargeError):
            self._show_file_too_large(exc)
            return
        ThemedMessageBox.warning(
            self,
            t("repair.failed_title"),
            self._qa_repair_error_text(exc),
        )

    _QA_REPAIR_ERROR_KEYS = frozenset(
        {
            "finding_not_found",
            "invalid_output",
            "no_cues_found",
            "empty_file",
            "invalid_file",
            "unknown_rule",
        }
    )

    def _qa_repair_error_text(self, exc: Exception) -> str:
        if isinstance(exc, QARepairError):
            if exc.error_type in self._QA_REPAIR_ERROR_KEYS:
                return t(f"repair.error.{exc.error_type}")
        return t("repair.error.generic")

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

    _STUDIO_ERROR_KEYS = frozenset(
        {
            "end_not_after_start",
            "overlaps_previous",
            "overlaps_next",
            "negative_time",
            "invalid_time",
            "empty_query",
            "index_out_of_range",
            "match_out_of_range",
        }
    )

    def _on_studio_edit_rejected(self, error_type: str) -> None:
        """Present a refused Studio edit; nothing was applied."""
        key = (
            f"studio.error.{error_type}"
            if error_type in self._STUDIO_ERROR_KEYS
            else "studio.error.generic"
        )
        ThemedMessageBox.warning(self, t("studio.reject_title"), t(key))

    def _find_case_sensitive(self) -> bool:
        return self.tgl_find_case.isChecked()

    def _tracked_match(self, query: str, case_sensitive: bool) -> Optional[CueMatch]:
        """The tracked match, if it still exists verbatim in the cues."""
        match = self._current_match
        if match is None:
            return None
        current = self.diff_viewer.edit_service.find_matches(
            self.diff_viewer.processed_items, query, case_sensitive
        )
        for candidate in current:
            if (candidate.cue_index, candidate.offset, candidate.length) == (
                match.cue_index,
                match.offset,
                match.length,
            ):
                return candidate
        return None

    def _on_find_next(self) -> None:
        query = self.studio_find_input.text()
        if not query:
            self.lbl_find_feedback.setText(t("studio.error.empty_query"))
            return
        case_sensitive = self._find_case_sensitive()
        match = self.diff_viewer.find_next_match(
            query, case_sensitive, *self._find_cursor
        )
        if match is None:
            self._current_match = None
            self.lbl_find_feedback.setText(t("studio.matches_none"))
            return
        self._current_match = match
        self._find_cursor = (match.cue_index, match.offset + max(1, match.length))
        self.diff_viewer.show_match(match)
        total = self.diff_viewer.count_edit_matches(query, case_sensitive)
        self.lbl_find_feedback.setText(t("studio.matches_count", count=total))

    def _on_replace_current(self) -> None:
        query = self.studio_find_input.text()
        if not query:
            self.lbl_find_feedback.setText(t("studio.error.empty_query"))
            return
        case_sensitive = self._find_case_sensitive()
        match = self._tracked_match(query, case_sensitive)
        if match is None:
            match = self.diff_viewer.find_next_match(
                query, case_sensitive, *self._find_cursor
            )
        if match is None:
            self._current_match = None
            self.lbl_find_feedback.setText(t("studio.matches_none"))
            return
        replacement = self.studio_replace_input.text()
        try:
            self.diff_viewer.replace_current_match(match, replacement)
        except StudioEditError as exc:
            self._on_studio_edit_rejected(exc.error_type)
            return
        self._current_match = None
        self._find_cursor = (match.cue_index, match.offset + len(replacement))
        self._on_find_next()

    def _on_replace_all(self) -> None:
        query = self.studio_find_input.text()
        if not query:
            self.lbl_find_feedback.setText(t("studio.error.empty_query"))
            return
        try:
            total = self.diff_viewer.replace_all_matches(
                query,
                self.studio_replace_input.text(),
                self._find_case_sensitive(),
            )
        except StudioEditError as exc:
            self._on_studio_edit_rejected(exc.error_type)
            return
        self._current_match = None
        self._find_cursor = (0, 0)
        self.lbl_find_feedback.setText(t("studio.replaced_count", count=total))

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
            path_item = QTableWidgetItem(f)
            size_bytes = os.path.getsize(f) if os.path.exists(f) else 0
            path_item.setData(Qt.ItemDataRole.UserRole, size_bytes)
            self.batch_table.setItem(row, 0, path_item)
            cell = QWidget()
            cell_layout = QVBoxLayout(cell)
            cell_layout.setContentsMargins(12, 5, 8, 5)
            cell_layout.setSpacing(0)
            name_lbl = QLabel(os.path.basename(f))
            name_lbl.setStyleSheet(
                f"font-size: 12.5px; font-weight: 600; color: {Styles.TEXT};"
                " background: transparent;"
            )
            path_lbl = QLabel(f)
            path_lbl.setStyleSheet(
                "font-family: 'JetBrains Mono'; font-size: 10.8px;"
                f" color: {Styles.TEXT_FAINT}; background: transparent;"
            )
            cell_layout.addWidget(name_lbl)
            cell_layout.addWidget(path_lbl)
            self.batch_table.setCellWidget(row, 0, cell)
            size = f"{size_bytes / 1024:.1f} KB"
            size_item = QTableWidgetItem(size)
            size_item.setFont(QFont("JetBrains Mono", 11))
            self.batch_table.setItem(row, 1, size_item)
            ext = os.path.splitext(f)[1].upper().lstrip(".")
            self._set_cell_pill(self.batch_table, row, 2, ext, "pill-neutral")
            self._set_cell_pill(
                self.batch_table, row, 3, t("batch.status_queued"), "pill-neutral"
            )
            self.batch_table.setRowHeight(row, 46)
        self._refresh_batch_pill()

    def _clear_batch_table(self) -> None:
        self.batch_table.setRowCount(0)
        self._batch_done_count = 0
        self._refresh_batch_pill()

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
        self._batch_done_count += 1
        self._refresh_batch_pill()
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
            self.cb_marian_unit,
            int(self.config_service.get("marian_unit_size", 3) or 3),
        )
        self.toggle_polish.setChecked(
            bool(self.config_service.get("polish_enabled", False))
        )

        self.toggle_hotwords.setChecked(
            bool(self.config_service.get("hotwords_enabled", True))
        )
        configured_domains = self.config_service.get("hotword_domains", [])
        self.txt_hotword_domains.setText(
            ", ".join(configured_domains)
            if isinstance(configured_domains, list)
            else ""
        )
        self._refresh_hotword_entries()

        self._select_combo_data(
            self.cb_source_lang, self.config_service.get("source_lang", "auto")
        )
        self._select_combo_data(
            self.cb_target_lang, self.config_service.get("target_lang", "es")
        )
        self._select_combo_data(
            self.cb_engine, self.config_service.get("preferred_engine", "marian")
        )
        self.toggle_clean.setChecked(bool(self.config_service.get("auto_clean", True)))
        self.toggle_preserve.setChecked(
            bool(self.config_service.get("preserve_format", True))
        )
        self.toggle_translate.setChecked(
            bool(self.config_service.get("translate_enabled", True))
        )
        self.toggle_parallel.setChecked(
            bool(self.config_service.get("parallel_enabled", True))
        )
        self._sync_theme_segmented()

    @staticmethod
    def _select_combo_data(combo: QComboBox, value: object) -> None:
        """Select the QComboBox item whose item data matches `value`, if found."""
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _persist_home_toggles(self) -> None:
        """Persist the translate/parallel home toggles as soon as they change."""
        self.config_service.set("translate_enabled", self.toggle_translate.isChecked())
        self.config_service.set("parallel_enabled", self.toggle_parallel.isChecked())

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

    def _refresh_hotword_entries(self) -> None:
        """Reload the user hot-word list from its file next to settings."""
        self._hotword_entries = load_user_rules(self.config_service.config_dir)
        self.lst_hotword_entries.clear()
        for entry in self._hotword_entries:
            if entry.wrong:
                label = f"{entry.language} · {' '.join(entry.wrong)} → {entry.phrase}"
            else:
                label = f"{entry.language} · {entry.phrase}"
            if entry.domain:
                label += f" · {entry.domain}"
            self.lst_hotword_entries.addItem(QListWidgetItem(label))

    def _add_hotword_entry(self) -> None:
        """Append the form's entry to the user dictionary and save it."""
        right = tuple(self.txt_hotword_right.text().split())
        if not right:
            return
        wrong = tuple(self.txt_hotword_wrong.text().split())
        entries = list(getattr(self, "_hotword_entries", []))
        entries.append(
            HotwordRule(
                rule_id=f"user-{len(entries) + 1}",
                language=str(self.cb_hotword_lang.currentData() or "es"),
                right=right,
                wrong=wrong,
                domain=self.txt_hotword_domain.text().strip().casefold() or None,
                rule_class="term" if not wrong else "nonword",
                bias=not wrong,
                source="user",
                layer="user",
            )
        )
        save_user_rules(self.config_service.config_dir, entries)
        self.txt_hotword_wrong.clear()
        self.txt_hotword_right.clear()
        self.txt_hotword_domain.clear()
        self._refresh_hotword_entries()

    def _remove_hotword_entry(self) -> None:
        """Drop the selected user entry from the dictionary file."""
        row = self.lst_hotword_entries.currentRow()
        entries = list(getattr(self, "_hotword_entries", []))
        if row < 0 or row >= len(entries):
            return
        del entries[row]
        save_user_rules(self.config_service.config_dir, entries)
        self._refresh_hotword_entries()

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
            self.config_service.set(
                "marian_unit_size", int(self.cb_marian_unit.currentData() or 1)
            ),
            self.config_service.set("polish_enabled", self.toggle_polish.isChecked()),
            self.config_service.set(
                "hotwords_enabled", self.toggle_hotwords.isChecked()
            ),
            self.config_service.set(
                "hotword_domains",
                [
                    part.strip().casefold()
                    for part in self.txt_hotword_domains.text().split(",")
                    if part.strip()
                ],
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
        head_text = QVBoxLayout()
        head_text.setSpacing(4)
        head_text.addWidget(self.lbl_history_title)
        head_text.addWidget(self.lbl_history_sub)
        head_row = QHBoxLayout()
        head_row.addLayout(head_text, stretch=1)
        self.lbl_history_pill = LamePill("", "neutral")
        head_row.addWidget(self.lbl_history_pill, alignment=Qt.AlignmentFlag.AlignTop)
        self.btn_history_refresh = LameButton(t("history.refresh"))
        self.btn_history_refresh.set_role("neutral")
        self.btn_history_refresh.setProperty("class", "btn-sm")
        self.btn_history_refresh.setFixedHeight(34)
        self.btn_history_refresh.setIcon(
            Icons.get_icon(
                "refresh",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
                size=14,
            )
        )
        self.btn_history_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_history_refresh.clicked.connect(self._refresh_history)
        head_row.addWidget(
            self.btn_history_refresh, alignment=Qt.AlignmentFlag.AlignTop
        )
        page_layout.addLayout(head_row)

        table_shell = LameFrame(card_spec)
        shell_layout = QVBoxLayout(table_shell)
        shell_layout.setContentsMargins(1, 1, 1, 1)
        self.history_table = QTableWidget()
        self.history_table.setColumnCount(9)
        self.history_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        history_header = self.history_table.horizontalHeader()
        if history_header is not None:
            history_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.history_table.setColumnWidth(0, 150)
        self.history_table.setColumnWidth(3, 170)
        self.history_table.setColumnWidth(8, 84)
        history_vheader = self.history_table.verticalHeader()
        if history_vheader is not None:
            history_vheader.setVisible(False)
        self.history_table.setShowGrid(False)
        self.history_table.setItemDelegate(RowBorderDelegate(self.history_table))
        self.history_table.setStyleSheet(
            "QTableWidget { background: transparent; border: none; }"
        )
        shell_layout.addWidget(self.history_table)
        page_layout.addWidget(table_shell, stretch=1)

        self.lbl_history_empty = QLabel(t("history.empty"))
        self.lbl_history_empty.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_MUTED};"
        )
        self.lbl_history_empty.setWordWrap(True)
        page_layout.addWidget(self.lbl_history_empty)
        self._refresh_history()
        return page

    def _set_cell_pill(
        self,
        table: QTableWidget,
        row: int,
        column: int,
        text: str,
        kind: str,
        dot: bool = False,
    ) -> None:
        # A replaced cell widget is not deleted by setCellWidget and would
        # linger at its old geometry; remove it explicitly first.
        old = table.cellWidget(row, column)
        if old is not None:
            table.removeCellWidget(row, column)
            old.deleteLater()
        table.setCellWidget(row, column, self._make_pill(text, kind, dot))

    @staticmethod
    def _make_pill(text: str, kind: str, dot: bool = False) -> QWidget:
        holder = PillHolder()
        holder_layout = QHBoxLayout(holder)
        holder_layout.setContentsMargins(6, 3, 6, 3)
        holder_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        if dot:
            dot_color = "#85D7AE" if Styles.is_dark() else "#146655"
            dot_label = QLabel()
            dot_label.setFixedSize(7, 7)
            dot_label.setStyleSheet(
                f"background-color: {dot_color}; border-radius: 3px;"
            )
            holder_layout.addWidget(dot_label)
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
            t("history.col_actions"),
        ]
        self.history_table.setHorizontalHeaderLabels([h.upper() for h in headers])
        _left_align_header(self.history_table)
        duration_header = self.history_table.horizontalHeaderItem(4)
        if duration_header is not None:
            duration_header.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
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
            operation = str(row.get("operation") or "")
            op_key = f"history.op_{operation}"
            op_text = t(op_key) if op_key in _KNOWN_HISTORY_OPS else operation
            self.history_table.setItem(index, 2, QTableWidgetItem(op_text))
            provider = str(row.get("requested_provider") or row.get("provider") or "")
            prov_key = f"pipeline.provider_{provider}"
            prov_text = (
                t(prov_key) if prov_key in _KNOWN_PROVIDERS else provider.capitalize()
            )
            self.history_table.setItem(index, 3, QTableWidgetItem(prov_text))
            if duration is None:
                duration_text = "—"
            elif duration >= 60_000:
                duration_text = (
                    f"{int(duration // 60000)}m {int(duration % 60000 // 1000):02d}s"
                )
            elif duration >= 1000:
                duration_text = f"{duration / 1000:.1f} s"
            else:
                duration_text = f"{duration} ms"
            duration_item = QTableWidgetItem(duration_text)
            duration_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            self.history_table.setItem(index, 4, duration_item)
            status_text = (
                "OK"
                if row.get("success")
                else str(row.get("error_type") or "error").upper()
            )
            old_pill = self.history_table.cellWidget(index, 5)
            if old_pill is not None:
                self.history_table.removeCellWidget(index, 5)
                old_pill.deleteLater()
            self.history_table.setCellWidget(
                index, 5, self._make_status_pill(status_text, bool(row.get("success")))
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
                self.history_table.setItem(index, 6, QTableWidgetItem("—"))
            # P1: parsed-but-unusable block count is visible, not discarded.
            parse_issues = row.get("parse_issues")
            self.history_table.setItem(
                index,
                7,
                QTableWidgetItem(str(parse_issues or 0)),
            )
            self.history_table.setCellWidget(
                index, 8, self._make_history_actions(file_path)
            )
        self.lbl_history_empty.setVisible(not rows)
        self.lbl_history_pill.setText(t("history.pill_runs", count=len(rows)))
        self.lbl_history_pill.set_kind("neutral")

    @staticmethod
    def _make_status_pill(text: str, success: bool) -> QWidget:
        """History status cell: a Lamé pill with its dot inside."""
        holder = PillHolder()
        holder_layout = QHBoxLayout(holder)
        holder_layout.setContentsMargins(6, 3, 6, 3)
        holder_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        pill = LamePill(text, "ok" if success else "err")
        if success:
            pill.set_dot(True)
        holder_layout.addWidget(pill)
        return holder

    def _make_history_actions(self, file_path: str) -> QWidget:
        """Per-row actions: open the run's file in Studio or reveal it."""
        holder = PillHolder()
        row_layout = QHBoxLayout(holder)
        row_layout.setContentsMargins(6, 3, 6, 3)
        row_layout.setSpacing(6)
        btn_studio = LameButton()
        btn_studio.set_role("neutral")
        btn_studio.setProperty("class", "btn-icon")
        btn_studio.setFixedSize(28, 28)
        btn_studio.setIcon(
            Icons.get_icon(
                "studio",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
                size=13,
            )
        )
        btn_studio.setToolTip(t("history.action_studio"))
        btn_studio.setAccessibleName(t("history.action_studio"))
        btn_studio.clicked.connect(
            lambda _checked=False, p=file_path: self._open_history_in_studio(p)
        )
        btn_folder = LameButton()
        btn_folder.set_role("neutral")
        btn_folder.setProperty("class", "btn-icon")
        btn_folder.setFixedSize(28, 28)
        btn_folder.setIcon(
            Icons.get_icon(
                "folder",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
                size=13,
            )
        )
        btn_folder.setToolTip(t("history.action_folder"))
        btn_folder.setAccessibleName(t("history.action_folder"))
        btn_folder.clicked.connect(
            lambda _checked=False, p=file_path: (
                reveal_path(p) if p and os.path.exists(p) else None
            )
        )
        row_layout.addWidget(btn_studio)
        row_layout.addWidget(btn_folder)
        row_layout.addStretch()
        return holder

    def _open_history_in_studio(self, path: str) -> None:
        """Load a history run's file into the Studio and switch to it."""
        if not path or not os.path.exists(path):
            return
        if self._heavy_worker_running():
            return
        self.current_subtitle_path = path
        fmt = self.subtitle_service.detect_format("", path)
        self._io_worker = SubtitleLoadWorker(self.subtitle_service, path, fmt)
        self._io_worker.completed.connect(self._on_preview_loaded)
        self._io_worker.failed.connect(self._on_preview_load_failed)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self._io_worker.start()
        self._switch_page(1)

    def _build_about_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(34, 26, 34, 30)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("background: transparent; border: none;")

        container = QWidget()
        container.setMaximumWidth(860)
        container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(20)

        page_head = QHBoxLayout()
        about_head_text = QVBoxLayout()
        about_head_text.setSpacing(4)
        self.lbl_about_title = QLabel(t("about.title"))
        self.lbl_about_title.setStyleSheet(
            f"font-family: 'Syne'; font-size: 26px; font-weight: 700; color: {Styles.TEXT};"
        )
        self.lbl_about_sub = QLabel(t("about.subtitle"))
        self.lbl_about_sub.setStyleSheet(
            f"font-size: 13px; color: {Styles.TEXT_MUTED};"
        )
        about_head_text.addWidget(self.lbl_about_title)
        about_head_text.addWidget(self.lbl_about_sub)
        page_head.addLayout(about_head_text, stretch=1)
        self.lbl_version_badge = LamePill(f"v{APP_VERSION}", "affirmative")
        page_head.addWidget(self.lbl_version_badge, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addLayout(page_head)

        header_card = LameFrame(container_spec)
        h_layout = QHBoxLayout(header_card)
        h_layout.setContentsMargins(22, 20, 22, 20)
        h_layout.setSpacing(18)

        logo = LogoBadge()
        logo.setFixedSize(58, 58)
        h_layout.addWidget(logo)

        h_info = QVBoxLayout()
        h_info.setSpacing(6)
        self.lbl_about_name = QLabel(f"SRT4U · {t('app.subtitle')}")
        self.lbl_about_name.setStyleSheet(
            f"font-family: 'Syne'; font-size: 20px; font-weight: 800; color: {Styles.TEXT};"
        )
        tag_row = QHBoxLayout()
        tag_row.setSpacing(8)
        self.lbl_about_platforms = LamePill("Windows · Linux · macOS", "info")
        tag_row.addWidget(self.lbl_about_platforms)
        v_status = QLabel(t("about.status"))
        v_status.setStyleSheet(f"font-size: 12px; color: {Styles.TEXT_MUTED};")
        v_status.setWordWrap(True)
        self.lbl_about_status = v_status
        tag_row.addWidget(v_status, stretch=1)

        app_desc = QLabel(t("about.desc"))
        app_desc.setStyleSheet(
            f"font-size: 12.5px; color: {Styles.TEXT_MUTED}; line-height: 1.45;"
        )
        app_desc.setWordWrap(True)
        self.lbl_about_desc = app_desc

        h_info.addWidget(self.lbl_about_name)
        h_info.addLayout(tag_row)
        h_info.addWidget(app_desc)
        h_layout.addLayout(h_info, stretch=1)

        layout.addWidget(header_card)

        dev_card = LameFrame(card_spec)
        d_layout = QVBoxLayout(dev_card)
        d_layout.setContentsMargins(20, 16, 20, 16)
        d_layout.setSpacing(12)

        dev_title = _make_kicker(t("about.author_title"))
        self.lbl_dev_title = dev_title
        d_layout.addWidget(dev_title)

        dev_row = QHBoxLayout()
        dev_row.setSpacing(14)
        initials = "".join(part[0] for part in APP_AUTHOR_NAME.split()[:2]).upper()
        avatar = LameFrame(container_spec)
        avatar.setFixedSize(44, 44)
        avatar_layout = QVBoxLayout(avatar)
        avatar_layout.setContentsMargins(0, 0, 0, 0)
        avatar_text = QLabel(initials)
        avatar_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar_text.setStyleSheet(
            f"color: {Styles.PRIMARY}; font-size: 14px; font-weight: 700;"
            " background: transparent;"
        )
        avatar_layout.addWidget(avatar_text)
        dev_row.addWidget(avatar)
        dev_texts = QVBoxLayout()
        dev_texts.setSpacing(2)
        dev_name = QLabel(APP_AUTHOR_NAME)
        dev_name.setStyleSheet(
            f"font-size: 14.5px; font-weight: 600; color: {Styles.TEXT};"
        )
        dev_texts.addWidget(dev_name)
        self.lbl_dev_role = QLabel(
            f"{t('about.author_role')} · {t('about.author_location')}"
        )
        self.lbl_dev_role.setStyleSheet(
            f"font-size: 12.2px; color: {Styles.TEXT_MUTED};"
        )
        dev_texts.addWidget(self.lbl_dev_role)
        dev_row.addLayout(dev_texts, stretch=1)
        d_layout.addLayout(dev_row)

        self.lbl_dev_bio = QLabel(t("about.author_bio"))
        self.lbl_dev_bio.setStyleSheet(
            f"font-size: 12.5px; color: {Styles.TEXT_MUTED}; line-height: 1.45;"
        )
        self.lbl_dev_bio.setWordWrap(True)
        d_layout.addWidget(self.lbl_dev_bio)

        links_row = QHBoxLayout()
        links_row.setSpacing(10)

        btn_github = LameButton(t("about.btn_profile") + f" (@{APP_GITHUB_OWNER})")
        btn_github.set_role("neutral")
        btn_github.setProperty("class", "btn-sm")
        btn_github.setFixedHeight(34)
        btn_github.setIcon(
            Icons.get_icon(
                "github",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
                size=14,
            )
        )
        btn_github.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_github.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(APP_GITHUB_PROFILE_URL))
        )
        self.btn_github = btn_github
        links_row.addWidget(btn_github)

        btn_repo = LameButton(t("about.btn_repo") + " (SRT4U)")
        btn_repo.set_role("neutral")
        btn_repo.setProperty("class", "btn-sm")
        btn_repo.setFixedHeight(34)
        btn_repo.setIcon(
            Icons.get_icon(
                "external",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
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

        lic_card = LameFrame(card_spec)
        l_layout = QVBoxLayout(lic_card)
        l_layout.setContentsMargins(20, 16, 20, 16)
        l_layout.setSpacing(12)

        lic_head = QHBoxLayout()
        lic_title = _make_kicker(t("about.license_title"))
        self.lbl_lic_title = lic_title
        lic_head.addWidget(lic_title)
        lic_head.addStretch()
        lic_head.addWidget(LamePill("GPL-3.0-only", "ok"))
        l_layout.addLayout(lic_head)

        lic_name = QLabel(t("about.license_name"))
        lic_name.setStyleSheet(
            f"font-size: 13.5px; font-weight: 600; color: {Styles.TEXT};"
        )
        lic_name.setWordWrap(True)
        self.lbl_lic_name = lic_name
        l_layout.addWidget(lic_name)

        self.lbl_lic_para = QLabel(t("about.license_desc"))
        self.lbl_lic_para.setStyleSheet(
            f"font-size: 12.2px; color: {Styles.TEXT_MUTED}; line-height: 1.5;"
        )
        self.lbl_lic_para.setWordWrap(True)
        l_layout.addWidget(self.lbl_lic_para)

        terms_grid = QGridLayout()
        terms_grid.setHorizontalSpacing(12)
        terms_grid.setVerticalSpacing(12)

        def term_rows(
            keys: list[str], icon_name: str, icon_color: str
        ) -> tuple[QVBoxLayout, list[QLabel]]:
            rows = QVBoxLayout()
            rows.setSpacing(5)
            labels: list[QLabel] = []
            for key in keys:
                row = QHBoxLayout()
                row.setSpacing(8)
                marker = QLabel()
                marker.setPixmap(Icons.get_pixmap(icon_name, color=icon_color, size=12))
                marker.setAlignment(Qt.AlignmentFlag.AlignTop)
                row.addWidget(marker)
                text = QLabel(t(key))
                text.setStyleSheet(f"font-size: 12px; color: {Styles.TEXT_MUTED};")
                text.setWordWrap(True)
                labels.append(text)
                row.addWidget(text, stretch=1)
                rows.addLayout(row)
            return rows, labels

        perm_card = LameFrame(container_spec)
        perm_layout = QVBoxLayout(perm_card)
        perm_layout.setContentsMargins(14, 12, 14, 12)
        perm_layout.setSpacing(6)
        self.lbl_perm_title = QLabel(t("about.perm_title"))
        self.lbl_perm_title.setStyleSheet(
            f"font-size: 12px; font-weight: 700; color: {Styles.PRIMARY};"
        )
        perm_layout.addWidget(self.lbl_perm_title)
        perm_rows, self._lic_perm_labels = term_rows(
            ["about.perm_1", "about.perm_2", "about.perm_3"],
            "check",
            Styles.PRIMARY,
        )
        perm_layout.addLayout(perm_rows)
        terms_grid.addWidget(perm_card, 0, 0)
        cond_card = LameFrame(container_spec)
        cond_layout = QVBoxLayout(cond_card)
        cond_layout.setContentsMargins(14, 12, 14, 12)
        cond_layout.setSpacing(6)
        self.lbl_restr_title = QLabel(t("about.restr_title"))
        self.lbl_restr_title.setStyleSheet(
            f"font-size: 12px; font-weight: 700; color: {Styles.INFO};"
        )
        cond_layout.addWidget(self.lbl_restr_title)
        cond_rows, self._lic_cond_labels = term_rows(
            ["about.restr_1", "about.restr_2", "about.restr_3"],
            "minus",
            Styles.INFO,
        )
        cond_layout.addLayout(cond_rows)
        terms_grid.addWidget(cond_card, 0, 1)
        l_layout.addLayout(terms_grid)

        lic_btn_row = QHBoxLayout()
        lic_btn_row.setSpacing(10)
        btn_view_lic = LameButton(t("about.btn_open_license"))
        btn_view_lic.set_role("neutral")
        btn_view_lic.setProperty("class", "btn-sm")
        btn_view_lic.setFixedHeight(34)
        btn_view_lic.setIcon(
            Icons.get_icon(
                "file-text",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
                size=14,
            )
        )
        btn_view_lic.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_view_lic.clicked.connect(self._open_license_file)
        self.btn_open_license = btn_view_lic
        lic_btn_row.addWidget(btn_view_lic)

        btn_cc_web = LameButton(t("about.btn_web_deed"))
        btn_cc_web.set_role("neutral")
        btn_cc_web.setProperty("class", "btn-sm")
        btn_cc_web.setFixedHeight(34)
        btn_cc_web.setIcon(
            Icons.get_icon(
                "external",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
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

    def _on_settings_lang_changed(self, index: int) -> None:
        code = self.cb_settings_lang.currentData()
        if code:
            self.i18n.set_language(code, save_to_config=True)
            if hasattr(self, "lbl_sidebar_lang"):
                self.lbl_sidebar_lang.setText(self._sidebar_lang_code())
            self.cb_settings_lang.set_code_tag(str(code))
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
            self.cb_engine.setItemText(0, t("home.engine_marian"))
            self.cb_engine.setItemText(1, t("home.engine_deepl"))
            self.cb_engine.setItemText(2, t("home.engine_google"))
            self.cb_engine.setItemText(3, t("home.engine_openai"))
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
            self.studio_find_input.setPlaceholderText(t("studio.find_placeholder"))
            self.studio_replace_input.setPlaceholderText(
                t("studio.replace_placeholder")
            )
            self.lbl_find_case.setText(t("studio.case_sensitive"))
            self.btn_find_next.setText(t("studio.btn_find_next"))
            self.btn_replace_one.setText(t("studio.btn_replace"))
            self.btn_replace_all.setText(t("studio.btn_replace_all"))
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
            self.lbl_clean_cta_hint.setMinimumWidth(
                self.lbl_clean_cta_hint.fontMetrics().horizontalAdvance(
                    t("clean.cta_hint")
                )
                + 24
            )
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
            self.lbl_retime_kicker.setText(t("retime.kicker").upper())
            self.lbl_retime_mode.setText(t("retime.mode_label"))
            for idx, mode_key in enumerate(
                ("retime.mode_fps", "retime.mode_shift", "retime.mode_scale")
            ):
                self.cb_retime_mode.setItemText(idx, t(mode_key))
            for field_name, label_key in (
                ("shift_ms", "retime.shift_label"),
                ("scale", "retime.scale_label"),
                ("fps_from", "retime.fps_from_label"),
                ("fps_to", "retime.fps_to_label"),
            ):
                self.retime_field_labels[field_name].setText(t(label_key))
            self.btn_run_retime.setText(t("retime.btn_apply"))
            self.lbl_extract_kicker.setText(t("extract.kicker").upper())
            if not getattr(self, "extract_media_path", None):
                self.lbl_extract_file.setText(t("extract.no_file"))
            self.btn_choose_extract.setText(t("extract.btn_choose"))
            self.lbl_extract_track.setText(t("extract.track_label"))
            self.lbl_extract_format.setText(t("extract.format_label"))
            self.cb_extract_format.setItemText(0, t("extract.fmt_native"))
            for idx, fmt_key in enumerate(
                (
                    "convert.fmt_srt",
                    "convert.fmt_vtt",
                    "convert.fmt_ass",
                ),
                start=1,
            ):
                self.cb_extract_format.setItemText(idx, t(fmt_key))
            self.btn_run_extract.setText(t("extract.btn_extract"))
            self._refresh_convert_chrome()
            self.convert_drop_zone.retranslate()

        if hasattr(self, "lbl_transcribe_title"):
            self.lbl_transcribe_title.setText(t("transcribe.title"))
            if not getattr(self, "current_media_path", None):
                self.lbl_transcribe_file.setText(t("transcribe.no_file"))
            self.lbl_transcribe_sub.setText(t("transcribe.subtitle"))
            self.lbl_transcribe_cta_hint.setText(t("transcribe.cta_hint"))
            self.lbl_transcribe_kicker.setText(t("transcribe.kicker_params").upper())
            self.lbl_transcribe_model.setText(t("transcribe.model"))
            self.lbl_transcribe_lang.setText(t("transcribe.language"))
            self.lbl_transcribe_format.setText(t("transcribe.format"))
            self.lbl_transcribe_device.setText(t("transcribe.device"))
            self.btn_choose_media.setText(t("transcribe.btn_choose"))
            self.btn_start_transcribe.setText(t("transcribe.btn_start"))
            transcribe_model_keys = ("transcribe.model_cohere",)
            for combo, keys in (
                (
                    self.cb_transcribe_model,
                    transcribe_model_keys,
                ),
                (
                    self.cb_transcribe_format,
                    (
                        "transcribe.fmt_srt_name",
                        "transcribe.fmt_vtt_name",
                        "transcribe.fmt_ass_name",
                    ),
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
            self.lbl_pipeline_kicker_models.setText(t("pipeline.kicker_models").upper())
            self.lbl_pipeline_kicker_stages.setText(t("pipeline.kicker_stages").upper())
            self.card_pipeline_clean.t_lbl.setText(t("pipeline.clean"))
            self.card_pipeline_clean.d_lbl.setText(t("pipeline.clean_desc"))
            self.card_pipeline_translate.t_lbl.setText(t("pipeline.translate"))
            self.card_pipeline_translate.d_lbl.setText(t("pipeline.translate_desc"))
            self.card_pipeline_qa.t_lbl.setText(t("pipeline.qa"))
            self.card_pipeline_qa.d_lbl.setText(t("pipeline.qa_desc"))
            self.card_pipeline_strict.t_lbl.setText(t("pipeline.strict"))
            self.card_pipeline_strict.d_lbl.setText(t("pipeline.strict_desc"))
            self.card_pipeline_burn.t_lbl.setText(t("pipeline.burn"))
            self.card_pipeline_burn.d_lbl.setText(t("pipeline.burn_desc"))
            self._refresh_pipeline_ribbon()
            pipeline_model_keys = ["transcribe.model_cohere"]
            for i, key in enumerate(pipeline_model_keys):
                self.cb_pipeline_model.setItemText(i, t(key))
            for i, key in enumerate(
                [
                    "pipeline.provider_marian",
                    "pipeline.provider_google",
                    "pipeline.provider_deepl",
                    "pipeline.provider_openai",
                    "pipeline.provider_ollama",
                    "pipeline.provider_llm",
                ]
            ):
                self.cb_pipeline_provider.setItemText(i, t(key))
            self.cb_pipeline_format.setItemText(0, t("transcribe.fmt_srt_name"))
            self.cb_pipeline_format.setItemText(1, t("transcribe.fmt_vtt_name"))
            self.cb_pipeline_format.setItemText(2, t("transcribe.fmt_ass_name"))
            self._sync_pipeline_combo_tags()
            self.btn_choose_pipeline.setText(t("pipeline.btn_choose"))
            self.btn_choose_video_out.setText(t("pipeline.btn_video_out"))
            self.btn_start_pipeline.setText(t("pipeline.btn_start"))
            self.lbl_pipeline_cta_note.setText(t("pipeline.cta_note"))

        if hasattr(self, "lbl_batch_title"):
            self.lbl_batch_title.setText(t("batch.title"))
            self.lbl_batch_sub.setText(t("batch.subtitle"))
            self.btn_add_batch.setText(t("batch.btn_add"))
            self.btn_clear_batch.setText(t("batch.btn_clear"))
            self.batch_table.setHorizontalHeaderLabels(
                [
                    t("batch.col_file").upper(),
                    t("batch.col_size").upper(),
                    t("batch.col_format").upper(),
                    t("batch.col_status").upper(),
                ]
            )
            _left_align_header(self.batch_table)
            self.btn_start_batch.setText(t("batch.btn_start"))
            self.btn_cancel_batch.setText(t("batch.btn_cancel"))
            self._refresh_batch_pill()

        if hasattr(self, "lbl_settings_title"):
            self.lbl_settings_title.setText(t("settings.title"))
            self.lbl_settings_sub.setText(t("settings.subtitle"))
            self.lbl_settings_pill.setText(t("settings.pill_local"))
            self.lbl_settings_pill.set_kind("neutral")
            self.lbl_appearance_title.setText(
                t("settings.kicker_appearance_lang").upper()
            )
            self.lbl_theme_label.setText(t("settings.theme_label"))
            self.btn_theme_dark.setText(t("settings.theme_dark"))
            self.btn_theme_light.setText(t("settings.theme_light"))
            self.btn_theme_auto.setText(t("settings.theme_auto"))
            self.lbl_lang_card_title.setText(t("settings.lang_card_title"))
            self.lbl_deepl_title.setText(t("settings.kicker_deepl").upper())
            self.lbl_deepl_desc.setText(t("settings.deepl_desc"))
            self.lbl_deepl_key_label.setText(t("settings.field_api_key"))
            self.lbl_deepl_plan_label.setText(t("settings.field_plan"))
            self.txt_deepl_key.setPlaceholderText(t("settings.deepl_placeholder"))
            self.rb_deepl_free.setText(t("settings.deepl_free"))
            self.rb_deepl_pro.setText(t("settings.deepl_pro"))
            self.lbl_openai_title.setText(t("settings.kicker_openai").upper())
            self.lbl_openai_key_label.setText(t("settings.field_api_key"))
            self.lbl_openai_url_label.setText(t("settings.field_url"))
            self.lbl_openai_model_label.setText(t("settings.field_model"))
            self.txt_openai_key.setPlaceholderText(t("settings.openai_key_placeholder"))
            self.txt_openai_url.setPlaceholderText(t("settings.openai_url_placeholder"))
            self.txt_openai_model.setPlaceholderText(
                t("settings.openai_model_placeholder")
            )
            self.lbl_marian_title.setText(t("settings.kicker_marian").upper())
            self.lbl_marian_desc.setText(t("settings.marian_desc"))
            self.lbl_marian_unit_label.setText(t("settings.marian_unit_label"))
            for unit_index, unit_size in enumerate((1, 2, 3)):
                self.cb_marian_unit.setItemText(
                    unit_index, t(f"settings.marian_unit_{unit_size}")
                )
            self.lbl_polish_enabled.setText(t("settings.polish_enabled"))
            self.lbl_polish_desc.setText(t("settings.polish_desc"))
            self.lbl_hotwords_title.setText(t("settings.kicker_hotwords").upper())
            self.lbl_hotwords_desc.setText(t("settings.hotwords_desc"))
            self.lbl_hotwords_enabled.setText(t("settings.hotwords_enabled"))
            self.lbl_hotwords_domains.setText(t("settings.hotwords_domains"))
            self.txt_hotword_domains.setPlaceholderText(
                t("settings.hotwords_domains_placeholder")
            )
            self.lbl_hotwords_entries.setText(t("settings.hotwords_entries"))
            self.txt_hotword_wrong.setPlaceholderText(t("settings.hotwords_wrong"))
            self.txt_hotword_right.setPlaceholderText(t("settings.hotwords_right"))
            self.txt_hotword_domain.setPlaceholderText(t("settings.hotwords_domain"))
            self.btn_hotword_add.setText(t("settings.hotwords_add"))
            self.btn_hotword_remove.setText(t("settings.hotwords_remove"))
            self.lbl_hotwords_hint.setText(t("settings.hotwords_hint"))
            self._refresh_api_key_toggles()
            self._refresh_deepl_chrome()
            self.btn_save_settings.setText(t("settings.btn_save"))
            self.lbl_save_hint.setText(t("settings.save_hint"))

        if hasattr(self, "lbl_completed_title"):
            self.lbl_completed_title.setText(t("completed.title"))
            self.lbl_completed_sub.setText(t("completed.subtitle"))
            self.card_lines.set_label(t("completed.card_lines"))
            self.card_deleted.set_label(t("completed.card_deleted"))
            self.card_time.set_label(t("completed.card_time"))
            self.card_lines.set_hint(t("completed.card_lines_hint"))
            self.card_deleted.set_hint(t("completed.card_deleted_hint"))
            self.card_time.set_hint(t("completed.card_time_hint"))
            for caption, caption_key in self._qa_captions:
                caption.setText(t(caption_key))
            for _value, band_label, band_key in self._band_stats:
                band_label.setText(t(band_key))
            self.btn_open_file.setText(t("completed.btn_open_file"))
            self.btn_open_folder.setText(t("completed.btn_open_folder"))
            self.btn_to_preview.setText(t("completed.btn_to_preview"))
            self.lbl_repair_title.setText(t("repair.findings_title").upper())
            self.btn_repair_all.setText(t("repair.btn_all"))
            self.lbl_completed_qa_title.setText(t("completed.qa_title").upper())
            if hasattr(self, "_completed_qa"):
                self._set_completed_qa(
                    *self._completed_qa,
                    **getattr(self, "_completed_qa_extra", {}),
                )
            self.lbl_summary_head.setText(t("completed.summary_title").upper())
            self.lbl_sum1.setText(t("completed.sum1"))
            self.lbl_sum2.setText(t("completed.sum2"))
            self.lbl_sum3.setText(t("completed.sum3"))

        if hasattr(self, "lbl_about_status"):
            self.lbl_about_title.setText(t("about.title"))
            self.lbl_about_sub.setText(t("about.subtitle"))
            self.lbl_version_badge.setText(f"v{APP_VERSION}")
            self.lbl_version_badge.set_kind("affirmative")
            self.lbl_about_name.setText(f"SRT4U · {t('app.subtitle')}")
            self.lbl_about_status.setText(t("about.status"))
            self.lbl_about_desc.setText(t("about.desc"))
            self.lbl_dev_title.setText(t("about.author_title").upper())
            self.lbl_dev_role.setText(
                f"{t('about.author_role')} · {t('about.author_location')}"
            )
            self.lbl_dev_bio.setText(t("about.author_bio"))
            self.btn_github.setText(t("about.btn_profile") + f" (@{APP_GITHUB_OWNER})")
            self.btn_repo.setText(t("about.btn_repo") + " (SRT4U)")
            self.lbl_lic_title.setText(t("about.license_title").upper())
            self.lbl_lic_name.setText(t("about.license_name"))
            self.lbl_lic_para.setText(t("about.license_desc"))
            self.lbl_perm_title.setText(t("about.perm_title"))
            self.lbl_restr_title.setText(t("about.restr_title"))
            for lic_label, lic_key in zip(
                self._lic_perm_labels,
                ["about.perm_1", "about.perm_2", "about.perm_3"],
                strict=True,
            ):
                lic_label.setText(t(lic_key))
            for lic_label, lic_key in zip(
                self._lic_cond_labels,
                ["about.restr_1", "about.restr_2", "about.restr_3"],
                strict=True,
            ):
                lic_label.setText(t(lic_key))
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
