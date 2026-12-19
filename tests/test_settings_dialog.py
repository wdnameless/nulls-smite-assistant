import os
import pytest

from core.advisor import Advisor
from helpers import FakeClient

CFG = {"language": "en", "keybinds": {}, "assistant_enabled": True, "assistant_draft": True,
       "assistant_items": True, "assistant_wave": True, "assistant_jungle": True,
       "assistant_minimap": True, "assistant_role": "jungle", "assistant_rank": "master",
       "assistant_enemies": [], "assistant_my_god": ""}


def test_settings_dialog_assistant_tab(qapp):
    from ui.settings_dialog import SettingsDialog
    d = SettingsDialog(CFG, None, app_version="1.4.2")
    tabs = [d.tabs.tabText(i) for i in range(d.tabs.count())]
    assert "Помощник" in tabs
    keys = set(d._assistant_boxes)
    assert {"assistant_enabled", "assistant_draft", "assistant_items",
            "assistant_wave", "assistant_jungle", "assistant_minimap"} <= keys
    assert d.cmb_assistant_rank.currentText() == "master"
    d.cmb_assistant_rank.setCurrentText("demigod")
    assert d._config["assistant_rank"] == "demigod"
    cb = d._assistant_boxes["assistant_minimap"]
    assert cb.isChecked()
    cb.setChecked(False)
    assert d._config["assistant_minimap"] is False
    assert d.btn_check_upd.text() == "Проверить обновления"
    assert d.lbl_app_ver.text().endswith("1.4.2")
    d.deleteLater()


def test_settings_default_keybinds(qapp):
    from ui.settings_dialog import SettingsDialog
    d = SettingsDialog(CFG, None, app_version="1.4.2")
    assert d._default_keybind("overlay_manager") == "Alt+G"
    assert d._default_keybind("minimap_toggle") == "Alt+N"
    assert d._default_keybind("camp_menu") == "Alt+J"
    d.deleteLater()


def test_tier_dialog_rows(qapp):
    from ui.assistant_panel import TierListDialog
    adv = Advisor(FakeClient(), rank="master")
    dlg = TierListDialog(adv, None)
    assert dlg.table.rowCount() == 4
    assert dlg.table.item(0, 1).text() == "Anubis"
    dlg.deleteLater()
