import pytest
from core.advisor import Advisor, normalize_role
from helpers import FakeClient, mk_build


@pytest.fixture
def fc():
    return FakeClient()


@pytest.fixture
def adv(fc):
    return Advisor(fc, rank="master")


def test_normalize_role():
    assert normalize_role("ADC") == "carry"
    assert normalize_role("jungler") == "jungle"
    assert normalize_role("nope") is None
    assert normalize_role(None) is None


def test_pick_recommendations_maps_fields(adv, fc):
    picks = adv.pick_recommendations("jungle", ["Thor", "Zeus"], limit=3)
    assert [p["name"] for p in picks] == ["Thor", "Zeus"]
    assert picks[0]["win_rate"] == pytest.approx(0.61)
    assert picks[0]["lower"] == pytest.approx(0.58)
    assert picks[0]["delta"] == pytest.approx(0.05)
    assert picks[0]["games"] == 120
    assert picks[0]["base_win_rate"] == pytest.approx(0.60)
    call = [c for c in fc.calls if c[0] == "picks_against"][0][1]
    assert call["role"] == "jungle"
    assert call["opponents"] == ["god_2", "god_3"]
    assert call["order"] == "best"
    assert call["limit"] == 5


def test_pick_recommendations_requires_role_and_enemies(adv, fc):
    assert adv.pick_recommendations(None, ["Thor"]) == []
    assert adv.pick_recommendations("jungle", []) == []
    assert not [c for c in fc.calls if c[0] == "picks_against"]


def test_team_winrates(adv):
    rows = adv.team_winrates(["Anubis", "Thor"])
    assert rows[0]["name"] == "Anubis" and rows[0]["win_rate"] == pytest.approx(0.62)
    assert rows[0]["games"] == 100 and rows[0]["pick_rate"] == pytest.approx(0.05)
    assert rows[1]["name"] == "Thor"


def test_matchups_vs_filters_enemies(adv):
    rows = adv.matchups_vs("Anubis", ["Thor", "Zeus"])
    assert [r["name"] for r in rows] == ["Thor", "Zeus"]
    assert rows[0]["delta"] == pytest.approx(0.02)
    assert rows[0]["games"] == 33


def test_tier_list_letters_and_query(adv, fc):
    tiers = adv.tier_list(role="jungle", rank="obsidian", limit=10, min_games=50, pool=80)
    assert [t["tier"] for t in tiers] == ["S", "B", "C", "D"]
    assert [t["name"] for t in tiers][:2] == ["Anubis", "Thor"]
    call = [c for c in fc.calls if c[0] == "god_stats"][-1][1]
    assert call == {"role": "jungle", "rank": "obsidian", "sort": "winRate",
                    "min_games": 50, "limit": 80}


def test_build_variants_groups_by_first_core_item(adv, fc):
    fc.builds = [
        mk_build("item_10", ["item_11"], result="win", opponents=["god_2"]),
        mk_build("item_10", ["item_12"], result="loss"),
        mk_build("item_11", ["item_13"], result="win"),
    ]
    bv = adv.build_variants("Anubis", "mid", ["Thor"], limit=5)
    assert bv["sample"] == 3
    assert len(bv["variants"]) == 1            # item_11 group has 1 game → filtered
    v = bv["variants"][0]
    assert v["lead"] == "item_10"
    assert v["lead_name"] == "Bancroft's Talon"
    assert v["games"] == 2 and v["wins"] == 1
    assert v["win_rate"] == pytest.approx(0.5)
    assert {f["id"] for f in v["follow"]} == {"item_11", "item_12"}
    assert v["vs_enemies"]["games"] == 1
    assert v["vs_enemies"]["win_rate"] == pytest.approx(1.0)


def test_item_recommendations_small_enemy_sample_uses_builds(adv, fc):
    fc.builds = [mk_build("item_10", ["item_11"], opponents=["god_2"]) for _ in range(3)]
    res = adv.item_recommendations("Anubis", "mid", ["Thor"], limit=6)
    assert res["source"] == "builds"
    assert res["sample"] == 3
    assert res["matched"] == 3
    assert res["matched_note"] is True
    items = {i["id"]: i for i in res["items"]}
    assert items["item_10"]["games"] == 3 and items["item_10"]["wins"] == 3
    assert items["item_10"]["win_rate"] == pytest.approx(1.0)
    assert items["item_10"]["name"] == "Bancroft's Talon"
    assert items["item_10"]["cost"] == 2300


def test_item_recommendations_enough_enemy_builds(adv, fc):
    fc.builds = ([mk_build("item_10", ["item_11"], opponents=["god_2"]) for _ in range(16)]
                 + [mk_build("item_12", opponents=[]) for _ in range(5)])
    res = adv.item_recommendations("Anubis", "mid", ["Thor"], limit=6)
    assert res["source"] == "vs_enemies"
    assert res["sample"] == 16
    assert res["matched"] == 16
    ids = [i["id"] for i in res["items"]]
    assert "item_10" in ids and "item_12" not in ids


def test_item_recommendations_overall_fallback(adv, fc):
    fc.builds = []
    res = adv.item_recommendations("Anubis", "mid", ["Thor"], limit=6)
    assert res["source"] == "overall"
    assert res["items"][0]["id"] == "item_11"
    assert res["items"][0]["name"] == "Soul Reaver"
    assert res["items"][0]["win_rate"] == pytest.approx(0.6)


def test_loadout(adv):
    lo = adv.loadout("Anubis", "mid")
    assert lo["starter"][0]["name"] == "Bancroft's Talon"   # higher useRate first
    assert lo["relic"][0]["name"] == "Typhon's Heart"
    assert lo["curio"][0]["name"] == "Rod of Tahuti"
