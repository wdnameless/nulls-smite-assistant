import os
import pytest
from core.qol import QoL, fmt_clock, fmt_countdown

ASSET = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "assets", "qol_timers.json")


@pytest.fixture(scope="module")
def qol():
    return QoL(ASSET)


def test_fmt_helpers():
    assert fmt_clock(83) == "1:23"
    assert fmt_clock(0) == "0:00"
    assert fmt_countdown(83) == "1:23"
    assert fmt_countdown(-5) == "0:00"
    assert fmt_countdown(0.4) == "0:00"


def test_wave_state_basic(qol):
    ws = qol.wave_state(0)
    assert ws["wave_no"] == 1
    assert ws["next_spawn_in"] == 30
    assert ws["next_mid_contact_in"] == 23
    assert ws["next_side_contact_in"] == 28
    assert ws["next_brute_at"] == 420
    assert ws["brutes_active"] is False

    ws = qol.wave_state(94)
    assert ws["wave_no"] == 4
    assert ws["next_spawn_in"] == 26
    assert ws["next_mid_contact_in"] == 19
    assert ws["next_side_contact_in"] == 24

    assert qol.wave_state(-1) is None
    assert qol.wave_state("bad") is None


def test_upcoming_clock_events(qol):
    evs = qol.upcoming_clock_events(94, horizon=600, limit=5)
    assert [e["label"] for e in evs][0].startswith("Первый мид-бафф")
    assert evs[0]["in"] == pytest.approx(1.0)
    assert all(e["in"] >= 0 for e in evs)
    labels = " | ".join(e["label"] for e in evs)
    assert "Moonlight Phase" in labels
    assert "Бруты" in labels
    assert len(evs) <= 5


def test_minimap_markers(qol):
    ms = {m["id"]: m for m in qol.minimap_markers(100, {})}
    assert set(ms) == {"harpies", "buff", "moon", "queen", "af", "fgp"}
    assert ms["harpies"]["in"] == pytest.approx(50.0)
    assert ms["buff"]["in"] == pytest.approx(-5.0)
    assert ms["buff"]["active"] is True
    assert ms["moon"]["in"] == pytest.approx(260.0)
    assert ms["queen"]["in"] == pytest.approx(620.0)
    # override positions
    ov = qol.minimap_markers(100, {"harpies": [0.3, 0.3]})
    h = [m for m in ov if m["id"] == "harpies"][0]
    assert (h["x"], h["y"]) == (0.3, 0.3)


def test_camps_and_calibration_points(qol):
    cps = qol.camp_points({})
    keys = [c[0] for c in cps]
    assert "blue" in keys and "cyclops" in keys
    assert len(cps) == 8
    blue = [c for c in cps if c[0] == "blue"][0]
    assert blue[4] == 180
    ov = qol.camp_points({"blue": [0.1, 0.2]})
    b2 = [c for c in ov if c[0] == "blue"][0]
    assert b2[2] == 0.1 and b2[3] == 0.2

    cal = qol.calibration_points({})
    ids = {c["id"] for c in cal}
    assert {"harpies", "buff", "moon", "queen", "af", "fgp", "blue", "red"} <= ids
    assert len(cal) == 14


def test_respawn_and_route(qol):
    assert qol.respawn_for("blue") == 180
    assert qol.respawn_for("cyclops") == 240
    assert qol.respawn_for("nope") is None
    assert len(qol.route("jungle")) >= 10
    assert qol.route("nope") == []
