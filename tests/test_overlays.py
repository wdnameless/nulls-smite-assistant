import os
import time

import pytest
from PyQt6.QtCore import QRect
from PyQt6.QtWidgets import QCheckBox

from core.advisor import Advisor
from core.qol import QoL
from helpers import FakeClient, mk_build, wait_until

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QOL_PATH = os.path.join(ROOT, "assets", "qol_timers.json")


def make_overlays(cfg=None):
    from ui.assistant_panel import AssistantOverlays
    cfg = cfg if cfg is not None else {
        "assistant_enabled": True, "assistant_draft": True, "assistant_items": True,
        "assistant_wave": True, "assistant_jungle": True, "assistant_minimap": True,
        "assistant_role": "jungle", "assistant_rank": "master",
        "assistant_enemies": [], "assistant_my_god": "",
    }
    fc = FakeClient()
    adv = Advisor(fc, rank="master")
    a = AssistantOverlays(cfg, adv, QoL(QOL_PATH), on_change=lambda: None,
                          anchor_provider=lambda: QRect(50, 50, 300, 300))
    return a, cfg, fc


def vis(a):
    return {k: a._cards[k].isVisible() for k in a._cards}


@pytest.fixture
def overlays(qapp):
    a, cfg, fc = make_overlays()
    yield a, cfg, fc
    try:
        if a.minimap.calibrating:
            a.minimap.finish_calibration(False)
    except Exception:
        pass
    for c in a._cards.values():
        c.hide()
    a.minimap.hide()
    if a._manager is not None:
        a._manager.hide()


def test_phase_visibility(qapp, overlays):
    a, cfg, _fc = overlays
    assert vis(a) == {"draft": False, "items": False, "timers": False, "jungle": False}
    a.set_game_active(True)
    assert not any(vis(a).values())                 # idle → nothing
    a.set_phase("draft")
    assert vis(a) == {"draft": True, "items": False, "timers": False, "jungle": False}
    a.on_clock_start(time.time() - 94)              # → ingame
    assert a.phase == "ingame"
    v = vis(a)
    assert v["draft"] is False and v["timers"] is True and v["jungle"] is True
    assert v["items"] is False                      # no god known yet
    assert a.minimap.isVisible()
    a.set_my_god("Anubis")
    assert a._cards["items"].isVisible()
    a.on_clock_stop()
    assert not any(vis(a).values())
    assert not a.minimap.isVisible()


def test_joust_mode_no_roles_no_jungle_overlay(qapp, overlays):
    a, cfg, _fc = overlays
    a.set_game_active(True)
    a.set_mode("Joust")
    assert a.no_roles is True
    a.set_phase("draft")
    ok = wait_until(qapp, lambda: "Совет по пику" in a.lbl_picks.text())
    assert ok, a.lbl_picks.text()
    assert "JOUST" in a.btn_role.text() and "БЕЗ РОЛЕЙ" in a.btn_role.text()
    assert "Тир-лист (все роли)" in a.lbl_tier.text()
    a.on_clock_start(time.time() - 10)
    assert not a._cards["jungle"].isVisible()
    assert a.minimap.isVisible()


def test_toggle_minimap(overlays):
    a, cfg, _fc = overlays
    a.set_game_active(True)
    a.on_clock_start(time.time() - 10)
    assert a.minimap.isVisible()
    a.toggle_minimap()
    assert cfg["assistant_minimap"] is False
    assert not a.minimap.isVisible()
    a.toggle_minimap()
    assert cfg["assistant_minimap"] is True
    assert a.minimap.isVisible()


def test_calibration_saves_geometry_and_points(overlays):
    a, cfg, _fc = overlays
    a.set_game_active(True)
    a.on_clock_start(time.time() - 10)
    a.start_minimap_calibration()
    assert a.minimap.calibrating is True
    a.minimap.setGeometry(120, 60, 300, 280)
    a.minimap._edit_points = {"harpies": [0.3, 0.3], "blue": [0.2, 0.75]}
    a.minimap.finish_calibration(True)
    assert cfg["minimap_rect"] == [120, 60, 300, 280]
    assert len(cfg["minimap_screen"]) == 2
    assert cfg["minimap_points"] == {"harpies": [0.3, 0.3], "blue": [0.2, 0.75]}
    assert a.minimap.calibrating is False
    assert a.minimap.isVisible()


def test_calibration_cancel_restores_rect(overlays):
    a, cfg, _fc = overlays
    a.set_game_active(True)
    a.on_clock_start(time.time() - 10)
    orig = a.minimap.geometry()
    a.start_minimap_calibration()
    a.minimap.setGeometry(100, 100, 200, 200)
    a.minimap.finish_calibration(False)
    assert a.minimap.geometry() == orig
    assert "minimap_rect" not in cfg


def test_mark_camps_and_tick_cleanup(overlays):
    a, cfg, _fc = overlays
    now = time.time()
    a.mark_camp("blue")
    assert 178 <= a._camp_timers["blue"] - now <= 181
    a.mark_camp("cyclops")
    assert 238 <= a._camp_timers["cyclops"] - now <= 241
    a.reset_camps()
    assert a._camp_timers == {}
    a.mark_camp("red")
    a._camp_timers["red"] = time.time() - 20     # expired 20s ago
    a._tick()
    assert "red" not in a._camp_timers


def test_manager_checkboxes_toggle_overlay(qapp, overlays):
    a, cfg, _fc = overlays
    a.set_game_active(True)
    a.on_clock_start(time.time() - 10)
    assert a._cards["timers"].isVisible()
    a.toggle_manager()
    assert a._manager is not None and a._manager.isVisible()
    cbs = a._manager.findChildren(QCheckBox)
    texts = [c.text() for c in cbs]
    assert len(cbs) == 5, texts
    assert any(t.startswith("Миникарта") for t in texts)
    wave_cb = [c for c in cbs if c.text().startswith("Таймеры")][0]
    assert wave_cb.isChecked()
    wave_cb.setChecked(False)
    assert cfg["assistant_wave"] is False
    assert not a._cards["timers"].isVisible()
    wave_cb.setChecked(True)
    assert a._cards["timers"].isVisible()
    a.toggle_manager()
    assert not a._manager.isVisible()


def test_draft_texts_async(qapp, overlays):
    a, cfg, _fc = overlays
    a.set_game_active(True)
    a.set_phase("draft")
    ok = wait_until(qapp, lambda: "Совет по пику" in a.lbl_picks.text()
                    and "Тир-лист" in a.lbl_tier.text(), timeout=5)
    assert ok, (a.lbl_picks.text(), a.lbl_tier.text())
    assert "Anubis" in a.lbl_tier.text()


def test_items_async(qapp, overlays):
    a, cfg, fc = overlays
    fc.builds = [mk_build("item_10", ["item_11"], opponents=[]) for _ in range(3)]
    a.set_game_active(True)
    a.set_my_god("Anubis")
    a.on_clock_start(time.time() - 10)
    ok = wait_until(qapp, lambda: "Bancroft's Talon" in a.lbl_items.text(), timeout=5)
    assert ok, a.lbl_items.text()
    assert "Стартер: Bancroft's Talon" in a.lbl_loadout.text()
    assert "Билды" in a.lbl_builds.text()


def test_minimap_paint_does_not_crash(qapp, overlays):
    a, cfg, _fc = overlays
    a.set_game_active(True)
    a.set_mode("Conquest")
    a.on_clock_start(time.time() - 100)
    a.mark_camp("blue")
    a.start_minimap_calibration()
    pm1 = a.minimap.grab()
    assert pm1 is not None and not pm1.isNull()
    a.minimap.finish_calibration(False)
    pm2 = a.minimap.grab()
    assert pm2 is not None and not pm2.isNull()


def test_set_draft_roster_autofills_enemies(qapp, overlays):
    a, cfg, _fc = overlays
    a.set_game_active(True)
    a.set_mode("Conquest")
    a.set_phase("draft")
    a.set_draft_roster(["Gilgamesh", "Charon"], ["Nemesis", "Bacchus"])
    assert cfg["assistant_enemies"] == ["Nemesis", "Bacchus"]
    assert "Nemesis, Bacchus" in a.btn_enemies.text()
    ok = wait_until(qapp, lambda: "Thor" in a.lbl_picks.text() and "Против врагов брать" in a.lbl_picks.text(), 5)
    assert ok, a.lbl_picks.text()
    a.set_draft_roster([], [])
    assert cfg["assistant_enemies"] == []
    assert a.btn_enemies.text() == "Враги: —"
