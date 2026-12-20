"""API key fields in Settings must mask secrets by default."""

from PyQt6.QtWidgets import QLineEdit

from application.services.i18n_service import t
from application.ui.main_window import MainWindow


def test_api_key_fields_start_in_password_mode(qtbot, qapp):
    win = MainWindow()
    qtbot.addWidget(win)
    assert win.txt_deepl_key.echoMode() == QLineEdit.EchoMode.Password
    assert win.txt_openai_key.echoMode() == QLineEdit.EchoMode.Password


def test_deepl_key_toggle_shows_and_hides(qtbot, qapp):
    win = MainWindow()
    qtbot.addWidget(win)
    assert win.btn_toggle_deepl_key.toolTip() == t("settings.show_api_key")
    assert win.btn_toggle_deepl_key.accessibleName() == t("settings.show_api_key")
    assert not win.btn_toggle_deepl_key.icon().isNull()

    win.btn_toggle_deepl_key.click()
    assert win.txt_deepl_key.echoMode() == QLineEdit.EchoMode.Normal
    assert win.btn_toggle_deepl_key.toolTip() == t("settings.hide_api_key")
    assert win.btn_toggle_deepl_key.accessibleName() == t("settings.hide_api_key")
    # Toggling one field must not affect the other.
    assert win.txt_openai_key.echoMode() == QLineEdit.EchoMode.Password

    win.btn_toggle_deepl_key.click()
    assert win.txt_deepl_key.echoMode() == QLineEdit.EchoMode.Password
    assert win.btn_toggle_deepl_key.toolTip() == t("settings.show_api_key")


def test_openai_key_toggle_shows_and_hides(qtbot, qapp):
    win = MainWindow()
    qtbot.addWidget(win)
    assert win.btn_toggle_openai_key.toolTip() == t("settings.show_api_key")
    assert win.btn_toggle_openai_key.accessibleName() == t("settings.show_api_key")
    assert not win.btn_toggle_openai_key.icon().isNull()

    win.btn_toggle_openai_key.click()
    assert win.txt_openai_key.echoMode() == QLineEdit.EchoMode.Normal
    assert win.btn_toggle_openai_key.toolTip() == t("settings.hide_api_key")
    assert win.btn_toggle_openai_key.accessibleName() == t("settings.hide_api_key")
    assert win.txt_deepl_key.echoMode() == QLineEdit.EchoMode.Password

    win.btn_toggle_openai_key.click()
    assert win.txt_openai_key.echoMode() == QLineEdit.EchoMode.Password
    assert win.btn_toggle_openai_key.toolTip() == t("settings.show_api_key")
