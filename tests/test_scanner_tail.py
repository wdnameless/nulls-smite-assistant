import datetime
import json
import os
import time

from helpers import wait_until

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_scanner_tails_game_log_into_signals(qapp, tmp_path, monkeypatch):
    """End-to-end: the real GameScanner thread tails a synthetic UE log
    and emits draft / pick / mode / match-clock / match-end signals."""
    from core.scanner import GameScanner

    with open(os.path.join(ROOT, "assets", "gods_db.json"), encoding="utf-8") as f:
        db = json.load(f)
    monkeypatch.setattr(GameScanner, "_load_gods_db",
                        lambda self: (list(db.get("name_to_slug", {}).keys()), []))
    monkeypatch.setattr(GameScanner, "_load_aliases", lambda self: {})

    log = tmp_path / "Hemingway.log"
    log.write_text("", encoding="utf-8")
    sc = GameScanner()
    sc.log_path = str(log)

    got = {"god": [], "ally": [], "clock": [], "ended": 0, "mode": [], "lobby": 0, "started": 0}
    sc.god_detected.connect(lambda g: got["god"].append(g))
    sc.ally_picked.connect(lambda s, g: got["ally"].append((s, g)))
    sc.match_clock_started.connect(lambda e: got["clock"].append(e))
    sc.match_ended.connect(lambda: got.__setitem__("ended", got["ended"] + 1))
    sc.game_mode_changed.connect(lambda m: got["mode"].append(m))
    sc.lobby_joined.connect(lambda: got.__setitem__("lobby", got["lobby"] + 1))
    sc.match_started.connect(lambda: got.__setitem__("started", got["started"] + 1))

    def append(*lines):
        with open(log, "a", encoding="utf-8") as f:
            for ln in lines:
                f.write(ln + "\n")
            f.flush()

    sc.start()
    try:
        time.sleep(0.5)  # let the tail loop open the empty file
        append("LogNet: Traveling to /Game/Maps/Joust/Year1/Season1/L_JS_S1_P")
        assert wait_until(qapp, lambda: "Joust" in got["mode"], 4)

        append("LogDraft: TransitionToDraftState CharacterDraft Setup")
        assert wait_until(qapp, lambda: got["lobby"] >= 1, 4)

        append("LogDraft: Ally 0 Skin Anubis")
        assert wait_until(qapp, lambda: got["ally"] == [(0, "Anubis")] and got["god"] == ["Anubis"], 4)

        append("LogWorld: Bringing World /Game/Maps/Joust/Year1/Season1/L_JS_S1_P up for play")
        assert wait_until(qapp, lambda: got["started"] >= 1, 4)

        append("[2026.12.19-06.45.07:250][123]LogGameMode: Display: Match State Changed from WaitingToStart to InProgress")
        assert wait_until(qapp, lambda: got["clock"], 4)
        want = time.mktime(datetime.datetime(2026, 12, 19, 6, 45, 7).timetuple()) + 0.250
        assert abs(got["clock"][0] - want) < 1e-6

        append("LogDraft: Ally 1 Skin Ah Puch")
        assert wait_until(qapp, lambda: (1, "Ah Puch") in got["ally"], 4)
        assert got["god"] == ["Anubis"]            # only slot 0 reports "my god"

        append("LogGameMode: Display: Match State Changed from InProgress to LeavingMap")
        assert wait_until(qapp, lambda: got["ended"] >= 1, 4)
    finally:
        sc.stop()
        sc.wait(3000)


def _make_scanner(tmp_path, monkeypatch, initial_text=""):
    from core.scanner import GameScanner
    with open(os.path.join(ROOT, "assets", "gods_db.json"), encoding="utf-8") as f:
        db = json.load(f)
    monkeypatch.setattr(GameScanner, "_load_gods_db",
                        lambda self: (list(db.get("name_to_slug", {}).keys()), []))
    monkeypatch.setattr(GameScanner, "_load_aliases", lambda self: {})
    log = tmp_path / "Hemingway.log"
    log.write_text(initial_text, encoding="utf-8")
    sc = GameScanner()
    sc.log_path = str(log)
    return sc, log


def test_scanner_roster_live_and_reset(qapp, tmp_path, monkeypatch):
    sc, log = _make_scanner(tmp_path, monkeypatch)
    rosters = []
    sc.draft_roster.connect(lambda al, en: rosters.append((list(al), list(en))))
    sc.start()
    try:
        time.sleep(0.4)
        with open(log, "a", encoding="utf-8") as f:
            f.write("LogDraft: TransitionToDraftState CharacterDraft Setup\n")
            f.write("LogHWBanPickDraft: Warning: Charon locked. Local Team: 1, Task Team: 1\n")
            f.write("LogHWBanPickDraft: Warning: Nemesis locked. Local Team: 1, Task Team: 2\n")
            f.write("LogHWBanPickDraft: Warning: Bacchus locked. Local Team: 1, Task Team: 2\n")
            f.write("LogHWBanPickDraft: Warning: Gilgamesh locked. Local Team: 1, Task Team: 1\n")
            # duplicate roster dump (game repeats locks) must not duplicate names
            f.write("LogHWBanPickDraft: Warning: Nemesis locked. Local Team: 1, Task Team: 2\n")
        assert wait_until(qapp, lambda: rosters and rosters[-1] == (["Charon", "Gilgamesh"], ["Nemesis", "Bacchus"]), 4), rosters
        # a new draft Setup clears the roster
        n = len(rosters)
        with open(log, "a", encoding="utf-8") as f:
            f.write("LogDraft: TransitionToDraftState CharacterDraft Setup\n")
        assert wait_until(qapp, lambda: len(rosters) > n and rosters[-1] == ([], []), 4), rosters
    finally:
        sc.stop()
        sc.wait(3000)


def test_scanner_mid_draft_pre_scan(qapp, tmp_path, monkeypatch):
    text = (
        "[2026.12.19-17.00.00:000][1]LogGameMode: Display: Match State Changed from InProgress to LeavingMap\n"
        "[2026.12.19-17.12.17:956][175]LogHemingwayUI: UHWDraftLobbyV2ScreenWidget::TransitionToDraftState - Current: [EHWDraftLobbyV2WidgetState::Setup] Desired: [EHWDraftLobbyV2WidgetState::CharacterDraft]\n"
        "[2026.12.19-17.13.17:132][450]LogHWBanPickDraft: Warning: Gilgamesh locked. Local Team: 1, Task Team: 1\n"
        "[2026.12.19-17.13.17:132][450]LogHWBanPickDraft: Warning: Da Ji locked. Local Team: 1, Task Team: 2\n"
        "[2026.12.19-17.13.17:132][450]LogHWBanPickDraft: Warning: Poseidon locked. Local Team: 1, Task Team: 2\n"
    )
    sc, log = _make_scanner(tmp_path, monkeypatch, initial_text=text)
    rosters, lobbies = [], []
    sc.draft_roster.connect(lambda al, en: rosters.append((list(al), list(en))))
    sc.lobby_joined.connect(lambda: lobbies.append(1))
    sc.start()
    try:
        assert wait_until(qapp, lambda: lobbies and rosters, 4), (lobbies, rosters)
        assert rosters[0] == (["Gilgamesh"], ["Da Ji", "Poseidon"])
    finally:
        sc.stop()
        sc.wait(3000)


def test_scanner_mid_match_after_draft_pre_scan(qapp, tmp_path, monkeypatch):
    """Draft happened, then map loaded with no InProgress line: must NOT be 'draft'
    and should sync the match clock from the map-load line."""
    text = (
        "[2026.12.19-17.12.08:111][603]LogGameMode: Display: Match State Changed from InProgress to LeavingMap\n"
        "[2026.12.19-17.12.17:956][175]LogHemingwayUI: UHWDraftLobbyV2ScreenWidget::TransitionToDraftState - Current: [EHWDraftLobbyV2WidgetState::Setup] Desired: [EHWDraftLobbyV2WidgetState::CharacterDraft]\n"
        "[2026.12.19-17.13.17:132][450]LogHWBanPickDraft: Warning: Da Ji locked. Local Team: 1, Task Team: 2\n"
        "[2026.12.19-17.13.34:809][180]LogWorld: Bringing World /Game/Maps/Conquest/Year0/F2P/L_CQ_F2P_P.L_CQ_F2P_P up for play (max tick rate 240) at 2026.12.19-19.13.34\n"
    )
    sc, log = _make_scanner(tmp_path, monkeypatch, initial_text=text)
    rosters, lobbies, clocks = [], [], []
    sc.draft_roster.connect(lambda al, en: rosters.append((list(al), list(en))))
    sc.lobby_joined.connect(lambda: lobbies.append(1))
    sc.match_clock_started.connect(lambda e: clocks.append(e))
    sc.start()
    try:
        assert wait_until(qapp, lambda: clocks, 4), (lobbies, clocks, rosters)
        want = time.mktime(datetime.datetime(2026, 12, 19, 17, 13, 34).timetuple()) + 0.809
        assert abs(clocks[0] - want) < 1e-6
        assert lobbies == [] and rosters == []
    finally:
        sc.stop()
        sc.wait(3000)
