import json
import os
import sys
from typing import Any, Dict, Optional

from ..logging_setup import get_logger
from .atomic_write import atomic_write_text

logger = get_logger("config")


class ConfigService:
    """Manage persistent user configuration and credentials."""

    DEFAULT_CONFIG = {
        "deepl_api_key": "",
        "deepl_type": "free",
        "openai_api_key": "",
        "openai_base_url": "https://api.openai.com/v1",
        "openai_model": "gpt-4o-mini",
        "source_lang": "auto",
        "target_lang": "es",
        "preferred_engine": "marian",
        "marian_unit_size": 3,
        "polish_enabled": False,
        "auto_clean": True,
        "preserve_format": True,
        "translate_enabled": True,
        "parallel_enabled": True,
        "theme_mode": "dark",
        "ui_language": "auto",
        "hotwords_enabled": True,
        "hotword_domains": [],
    }

    def __init__(self) -> None:
        self.config_dir = self._get_config_dir()
        self.config_file = os.path.join(self.config_dir, "settings.json")
        self.config: Dict[str, Any] = dict(self.DEFAULT_CONFIG)
        self.load_error: Optional[str] = None
        self.save_error: Optional[str] = None
        self.load()

    def _get_config_dir(self) -> str:
        if os.name == "nt":
            base = os.environ.get("APPDATA", os.path.expanduser("~"))
        elif sys.platform == "darwin":
            base = os.path.expanduser("~/Library/Application Support")
        else:
            base = os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config"))

        path = os.path.join(base, "SRT4U")
        os.makedirs(path, exist_ok=True)
        if os.name != "nt":
            os.chmod(path, 0o700)
        return path

    def load(self) -> None:
        """Load configuration from disk, falling back to defaults if absent."""
        if not os.path.exists(self.config_file):
            return
        try:
            with open(self.config_file, "r", encoding="utf-8") as config_file:
                data = json.load(config_file)
            if not isinstance(data, dict):
                raise ValueError("configuration payload is not a JSON object")
            self.config.update(data)
            if os.name != "nt":
                os.chmod(self.config_file, 0o600)
            self.load_error = None
        except Exception as exc:  # noqa: BLE001
            self.load_error = type(exc).__name__
            logger.warning(
                "Could not load configuration (%s); falling back to default values",
                type(exc).__name__,
            )
            try:
                import shutil

                shutil.copy2(self.config_file, f"{self.config_file}.corrupt")
            except OSError:
                logger.debug("Could not back up the corrupt configuration file")

    def save(self) -> bool:
        """Write configuration atomically with 0600 permissions.

        H4: write a sibling temp, fsync, chmod, then ``os.replace``, so an
        interruption cannot truncate the existing settings.
        """
        try:
            os.makedirs(self.config_dir, exist_ok=True)
            if os.name != "nt":
                os.chmod(self.config_dir, 0o700)
            payload = json.dumps(self.config, indent=2, ensure_ascii=False)
            atomic_write_text(
                self.config_file,
                payload,
                encoding="utf-8",
                permissions=0o600 if os.name != "nt" else None,
            )
            self.save_error = None
            return True
        except Exception as exc:  # noqa: BLE001
            self.save_error = type(exc).__name__
            logger.error("Could not save configuration (%s)", type(exc).__name__)
            return False

    def get(self, key: str, default: Any = None) -> Any:
        return self.config.get(key, self.DEFAULT_CONFIG.get(key, default))

    def set(self, key: str, value: Any) -> bool:
        """Assign a value and persist. Return False if writing to disk failed."""
        self.config[key] = value
        return self.save()
