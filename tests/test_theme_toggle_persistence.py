"""Regression tests for audit item D6 (persist theme and home toggles).

The theme mode and the translate/parallel home toggles used to be
session-only state: they reset on every launch. They now round-trip
through ``settings.json`` like the rest of the home options, and a
settings file written before they existed loads with today's defaults.
"""

import json
from pathlib import Path

from application.services.config_service import ConfigService
from application.ui.main_window import MainWindow

OLD_KEYS_PAYLOAD = {
    "deepl_api_key": "",
    "deepl_type": "free",
    "openai_api_key": "",
    "openai_base_url": "https://api.openai.com/v1",
    "openai_model": "gpt-4o-mini",
    "source_lang": "auto",
    "target_lang": "en",
    "preferred_engine": "google",
    "auto_clean": True,
    "preserve_format": True,
    "ui_language": "auto",
}


def _make_window(qtbot):
    win = MainWindow()
    qtbot.addWidget(win)
    win.show()
    return win


def _seed_config(**values):
    service = ConfigService()
    for key, value in values.items():
        service.set(key, value)


def test_theme_mode_round_trip(qtbot):
    win = _make_window(qtbot)
    win._set_theme_mode("light")
    assert ConfigService().get("theme_mode") == "light"
    win.close()

    reopened = _make_window(qtbot)
    assert reopened.theme_mode == "light"
    assert reopened.dark_mode is False
    assert reopened.btn_theme_light.isChecked()
    assert not reopened.btn_theme_dark.isChecked()
    reopened.close()


def test_theme_mode_auto_round_trip(qtbot):
    win = _make_window(qtbot)
    win._set_theme_mode("auto")
    win.close()

    reopened = _make_window(qtbot)
    assert reopened.theme_mode == "auto"
    assert reopened.btn_theme_auto.isChecked()
    reopened.close()


def test_theme_mode_defaults_to_dark(qtbot):
    win = _make_window(qtbot)
    assert win.theme_mode == "dark"
    assert win.dark_mode is True
    assert win.btn_theme_dark.isChecked()
    win.close()


def test_unknown_theme_mode_falls_back_to_dark(qtbot):
    _seed_config(theme_mode="neon")
    win = _make_window(qtbot)
    assert win.theme_mode == "dark"
    assert win.dark_mode is True
    win.close()


def test_translate_toggle_round_trip(qtbot):
    win = _make_window(qtbot)
    win.toggle_translate.setChecked(False)
    assert ConfigService().get("translate_enabled") is False
    win.close()

    reopened = _make_window(qtbot)
    assert not reopened.toggle_translate.isChecked()
    reopened.close()


def test_parallel_toggle_round_trip(qtbot):
    win = _make_window(qtbot)
    win.toggle_parallel.setChecked(False)
    assert ConfigService().get("parallel_enabled") is False
    win.close()

    reopened = _make_window(qtbot)
    assert not reopened.toggle_parallel.isChecked()
    reopened.close()


def test_home_toggles_default_on(qtbot):
    win = _make_window(qtbot)
    assert win.toggle_translate.isChecked()
    assert win.toggle_parallel.isChecked()
    win.close()


def test_settings_without_new_keys_load_with_defaults(qtbot):
    config_file = Path(ConfigService().config_file)
    config_file.write_text(json.dumps(OLD_KEYS_PAYLOAD), encoding="utf-8")

    fresh = ConfigService()
    assert fresh.get("theme_mode") == "dark"
    assert fresh.get("translate_enabled") is True
    assert fresh.get("parallel_enabled") is True
    assert fresh.get("target_lang") == "en"

    win = _make_window(qtbot)
    assert win.theme_mode == "dark"
    assert win.toggle_translate.isChecked()
    assert win.toggle_parallel.isChecked()
    win.close()


def test_removed_engine_in_old_settings_resolves_to_marian(qtbot):
    """A settings file naming a removed remote engine opens on Marian.

    The correction is declared and benign (the P1b pattern): the window
    never errors and never hangs on a provider that no longer exists.
    """
    config_file = Path(ConfigService().config_file)
    config_file.write_text(json.dumps(OLD_KEYS_PAYLOAD), encoding="utf-8")

    win = _make_window(qtbot)
    assert win.cb_engine.currentData() == "marian"
    win.close()
