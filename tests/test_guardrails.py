"""Guardrail tests: mechanized forms of rules that used to be prose-only.

Each test pins one invariant the engineering manual (AGENTS.md) states, so a
regression fails the suite instead of relying on an agent remembering the
rule: no agent diaries in the tree, Qt confined to two service modules, no
emojis or hardcoded prose in the UI, no faster-whisper anywhere in the
product, front-ends that never touch concrete provider classes, and the
linter/audit markers that existing code carries on purpose.
"""

import ast
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_DIARY_NAMES = {"progress.md", "plan.md"}
_SKIPPED_DIRS = {".git", ".venv", "__pycache__", "node_modules"}


def _walk_files(base):
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [
            name
            for name in dirnames
            if name not in _SKIPPED_DIRS and not name.endswith(".egg-info")
        ]
        for filename in filenames:
            yield Path(dirpath) / filename


def test_no_agent_diary_files_in_the_tree():
    """Agent working diaries live outside the repo (AGENTS.md section 1)."""
    offenders = [
        str(path.relative_to(ROOT))
        for path in _walk_files(ROOT)
        if path.name.lower() in _DIARY_NAMES
    ]
    assert offenders == []


def _module_level_pyqt_importers(package_dir):
    importers = set()
    for path in sorted(package_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            if any(name == "PyQt6" or name.startswith("PyQt6.") for name in names):
                importers.add(path.name)
    return importers


def test_only_two_service_modules_import_pyqt6_at_module_level():
    """The headless core stays Qt-free outside the two known exceptions."""
    importers = _module_level_pyqt_importers(ROOT / "application" / "services")
    assert importers == {"i18n_service.py", "video_burner_service.py"}


# Emoji ranges (pictographs, misc symbols, dingbats, supplemental symbols)
# plus the variation selector and keycap mark; the scan covers ui/ only.
_EMOJI_RANGES = ((0x1F000, 0x1FAFF), (0x2600, 0x27BF), (0x2B00, 0x2BFF))
_EMOJI_SINGLES = {0xFE0F, 0x20E3}


def _is_emoji(char):
    codepoint = ord(char)
    return codepoint in _EMOJI_SINGLES or any(
        low <= codepoint <= high for low, high in _EMOJI_RANGES
    )


def test_no_emojis_in_ui_sources():
    """Icons are SVG (application/ui/icons.py); emoji break Qt/X11 fonts."""
    offenders = []
    for path in sorted((ROOT / "application" / "ui").rglob("*.py")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for char in line:
                if _is_emoji(char):
                    offenders.append(
                        f"{path.relative_to(ROOT)}:{lineno}: U+{ord(char):04X}"
                    )
    assert offenders == []


def test_faster_whisper_is_not_part_of_the_product():
    """Whisper stays removed (P1b): no product module may import it back.

    P4 amendment: CTranslate2 and SentencePiece return as the declared
    Marian runtime, importable only inside translation_marian.py.
    """
    banned = {"faster_whisper"}
    marian_only = {"ctranslate2", "sentencepiece"}
    offenders = []
    for path in sorted((ROOT / "application").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        leaked = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                leaked.update(
                    alias.name.split(".")[0]
                    for alias in node.names
                    if alias.name.split(".")[0] in banned
                )
                if path.name != "translation_marian.py":
                    leaked.update(
                        alias.name.split(".")[0]
                        for alias in node.names
                        if alias.name.split(".")[0] in marian_only
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module.split(".")[0] in banned:
                    leaked.add(node.module.split(".")[0])
                if (
                    path.name != "translation_marian.py"
                    and node.module.split(".")[0] in marian_only
                ):
                    leaked.add(node.module.split(".")[0])
        if leaked:
            offenders.append(f"{path.relative_to(ROOT)}: {sorted(leaked)}")
    assert offenders == []
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "faster-whisper" not in pyproject
    assert "faster_whisper" not in pyproject
    assert "ctranslate2" in pyproject


def test_remote_translation_providers_are_not_part_of_the_product():
    """The remote translation providers stay removed (decision 2027-01-02).

    Marian is the only registered translation provider, and no product
    module may define or import the removed remote backends back.
    """
    from application.services.translation_providers import ProviderRegistry

    names = set(ProviderRegistry.names())
    assert "marian" in names
    assert names.isdisjoint({"google", "deepl", "openai", "llm", "ollama"})
    banned = {"GoogleProvider", "DeepLProvider", "OpenAICompatibleProvider"}
    offenders = []
    for path in sorted((ROOT / "application").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        leaked = {name for name in banned if name in text}
        if leaked:
            offenders.append(f"{path.relative_to(ROOT)}: {sorted(leaked)}")
    assert offenders == []


_CONCRETE_PROVIDERS = {
    "MarianProvider",
}


def _imported_names(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.asname or alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(alias.asname or alias.name for alias in node.names)
    return names


def test_front_ends_never_import_concrete_provider_classes():
    """CLI and API go through the registry/services, never a provider class."""
    front_ends = [ROOT / "application" / "cli.py"]
    front_ends += sorted((ROOT / "application" / "api").rglob("*.py"))
    offenders = [
        f"{path.relative_to(ROOT)}: {sorted(_imported_names(path) & _CONCRETE_PROVIDERS)}"
        for path in front_ends
        if _imported_names(path) & _CONCRETE_PROVIDERS
    ]
    assert offenders == []


# Markers that carry audit or tooling meaning in the file that hosts them;
# removing one silently drops the context it records (AGENTS.md section 9).
_MARKERS = (
    ("application/services/subtitle_service.py", "deep-audit D4"),
    ("application/services/subtitle_service.py", "deep-audit H2"),
    ("tests/test_cli.py", "deep-audit H1/M7"),
    ("tests/test_history_store.py", "deep-audit H1/M7"),
    ("application/ui/main_window.py", "# noqa: N802"),
    ("application/services/__init__.py", "# noqa: F401"),
)


def test_linter_directives_and_audit_markers_are_preserved():
    # Whitespace is collapsed before matching: a tag may wrap across lines.
    missing = []
    for relpath, needle in _MARKERS:
        text = " ".join((ROOT / relpath).read_text(encoding="utf-8").split())
        if " ".join(needle.split()) not in text:
            missing.append(f"{relpath}: {needle}")
    assert missing == []


_TEXT_CALLS = {"QLabel", "setText", "setWindowTitle"}


def _looks_like_prose(literal):
    words = [token for token in literal.split() if any(c.isalpha() for c in token)]
    return len(words) >= 2


def test_ui_text_calls_receive_no_hardcoded_prose():
    """User-visible prose goes through i18n_service.t(), never a literal.

    Only QLabel/setText/setWindowTitle calls are scanned, and a literal is
    prose when it holds two or more letter-bearing words; brand strings,
    licence ids and time-format skeletons stay legal, as do the data values
    handed to combo boxes (display text there is set via i18n separately).
    """
    offenders = []
    for path in sorted((ROOT / "application" / "ui").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = (
                func.attr
                if isinstance(func, ast.Attribute)
                else getattr(func, "id", None)
            )
            if name not in _TEXT_CALLS:
                continue
            for arg in node.args:
                if (
                    isinstance(arg, ast.Constant)
                    and isinstance(arg.value, str)
                    and _looks_like_prose(arg.value)
                ):
                    offenders.append(
                        f"{path.relative_to(ROOT)}:{node.lineno}: {name}({arg.value!r})"
                    )
    assert offenders == []
