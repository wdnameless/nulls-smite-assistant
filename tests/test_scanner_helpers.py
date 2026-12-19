import datetime
import json
import os
import time

import pytest

from core.scanner import GameScanner


def test_line_epoch():
    line = "[2026.12.19-04.43.53:020][685]LogGameState: Display: Match State Changed from WaitingToStart to InProgress"
    got = GameScanner._line_epoch(line)
    want = time.mktime(datetime.datetime(2026, 12, 19, 4, 43, 53).timetuple()) + 0.020
    assert got == pytest.approx(want, abs=1e-6)
    assert isinstance(GameScanner._line_epoch("no prefix"), float)


def test_detect_mode_in_text():
    assert GameScanner._detect_mode_in_text(
        "SeamlessTravel to: /Game/Maps/Joust/Year1/Season1/L_JS_S1_P") == "Joust"
    assert GameScanner._detect_mode_in_text(
        "StartLoadingDestination to: /Game/Maps/Conquest/S1/L_CQ") == "Conquest"
    assert GameScanner._detect_mode_in_text(
        "ActivateLevel /Game/Maps/Lobbies/MatchLobby/L_MatchLobby_Lights_Joust_Order 1 1 0") == "Joust"
    assert GameScanner._detect_mode_in_text("/Game/Maps/Lobbies/L_MainMenu") is None
    # last mention wins
    txt = ("/Game/Maps/Conquest/A ... later ... "
           "/Game/Maps/Joust/Year1/Season1/L_JS_S1_P")
    assert GameScanner._detect_mode_in_text(txt) == "Joust"


def _bare_scanner():
    sc = GameScanner.__new__(GameScanner)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "assets", "gods_db.json"), encoding="utf-8") as f:
        db = json.load(f)
    sc.english_gods = list(db.get("name_to_slug", {}).keys())
    sc.aliases = {}
    sc.new_gods = []
    return sc


def test_match_god_name():
    sc = _bare_scanner()
    assert sc._match_god_name("Ah Puch") == "Ah Puch"
    assert sc._match_god_name("Anubis") == "Anubis"
    assert sc._match_god_name("Definitely Not A God") is None



def test_parse_draft_lock():
    sc = _bare_scanner()
    line = ("[2026.12.19-17.13.17:132][450]LogHWBanPickDraft: Warning: Nemesis locked. "
            "Local Team: 1, Task Team: 2")
    assert sc._parse_draft_lock(line) == ("Nemesis", True)
    line2 = ("[2026.12.19-17.13.17:132][450]LogHWBanPickDraft: Warning: Gilgamesh locked. "
             "Local Team: 1, Task Team: 1")
    assert sc._parse_draft_lock(line2) == ("Gilgamesh", False)
    # not a lock line / unknown god / selected (not locked)
    assert sc._parse_draft_lock("LogHWBanPickDraft: Warning: Nox selected. Local Team: 1, Task Team: 2") is None
    assert sc._parse_draft_lock("LogHWBanPickDraft: Warning: Nobody locked. Local Team: 1, Task Team: 2") is None
    assert sc._parse_draft_lock("Ally 0 Skin Anubis") is None
