"""Shared test doubles: FakeClient (SmiteBrain stand-in) + build helpers."""
import time


GODS = {"god_1": "Anubis", "god_2": "Thor", "god_3": "Zeus", "god_4": "Ah Puch"}
ITEMS = {
    "item_10": {"id": "item_10", "name": "Bancroft's Talon", "cost": 2300},
    "item_11": {"id": "item_11", "name": "Soul Reaver", "cost": 2950},
    "item_12": {"id": "item_12", "name": "Typhon's Heart", "cost": 2600},
    "item_13": {"id": "item_13", "name": "Rod of Tahuti", "cost": 3000},
    "item_14": {"id": "item_14", "name": "Spear of the Magus", "cost": 2700},
}


def mk_build(lead, extras=(), result="win", opponents=()):
    eq = [{"slot": "core", "position": 1, "item": lead}]
    for i, it in enumerate(extras, start=2):
        eq.append({"slot": "core", "position": i, "item": it})
    return {"result": result, "opponents": list(opponents), "equipment": eq}


class FakeClient:
    """Deterministic stand-in for SmiteBrainClient (no network)."""

    def __init__(self):
        self.calls = []
        self.stats_rows = [
            {"god": gid, "winRate": round(0.62 - i * 0.01, 4),
             "winRateLowerBound": round(0.60 - i * 0.01, 4), "pickRate": 0.05, "games": 100 + i}
            for i, gid in enumerate(GODS)
        ]
        self.builds = None          # list of builds for recent_builds()
        self.detail = None          # override god_detail dict
        self.picks = [
            {"god": "god_2", "winRate": 0.60,
             "against": {"winRate": 0.61, "winRateLowerBound": 0.58, "winRateUpperBound": 0.64,
                         "delta": 0.05, "games": 120},
             "matchups": []},
            {"god": "god_3", "winRate": 0.54,
             "against": {"winRate": 0.55, "winRateLowerBound": 0.50, "winRateUpperBound": 0.60,
                         "delta": -0.01, "games": 90},
             "matchups": []},
        ]
        self.matchups = {"matchups": [
            {"opponent": "god_2", "games": 33, "winRate": 0.52, "delta": 0.02, "winRateLowerBound": 0.4},
            {"opponent": "god_3", "games": 21, "winRate": 0.48, "delta": -0.03, "winRateLowerBound": 0.3},
            {"opponent": "god_99", "games": 10, "winRate": 0.5, "delta": 0.0, "winRateLowerBound": 0.3},
        ]}

    def names(self, refresh=False):
        rows = [{"id": g, "name": n, "slug": n.lower().replace(" ", "-"), "type": "god"}
                for g, n in GODS.items()]
        return {"rows": rows}

    def name(self, ident):
        return GODS.get(ident, ident)

    def resolve_id(self, value):
        if not value:
            return value
        s = str(value)
        if s.startswith("god_"):
            return s
        low = "".join(ch for ch in s.lower() if ch.isalnum())
        for gid, n in GODS.items():
            if "".join(ch for ch in n.lower() if ch.isalnum()) == low:
                return gid
        return s

    def items(self, refresh=False):
        return dict(ITEMS)

    def god_stats(self, role=None, rank=None, window=None, sort=None, min_games=None,
                  limit=300, refresh=False):
        self.calls.append(("god_stats", dict(role=role, rank=rank, sort=sort,
                                             min_games=min_games, limit=limit)))
        return [dict(r) for r in self.stats_rows]

    def god_detail(self, god, role=None, rank=None, window=None, min_games=None,
                   limit=10, refresh=False):
        self.calls.append(("god_detail", dict(god=god, role=role)))
        if self.detail is not None:
            return dict(self.detail)
        return {
            "starters": [{"item": "item_10", "games": 20, "wins": 11, "winRate": 0.55, "useRate": 0.6},
                         {"item": "item_11", "games": 8, "wins": 4, "winRate": 0.5, "useRate": 0.2}],
            "relics": [{"item": "item_12", "games": 30, "wins": 18, "winRate": 0.6, "useRate": 0.7}],
            "curios": [{"item": "item_13", "games": 40, "wins": 20, "winRate": 0.5, "useRate": 1.0}],
            "core": [{"item": "item_11", "games": 25, "wins": 15, "winRate": 0.6, "useRate": 0.7}],
        }

    def picks_against(self, role, opponents, rank=None, window=None, min_games=None,
                      limit=None, order=None, refresh=False):
        self.calls.append(("picks_against", dict(role=role, opponents=list(opponents),
                                                  order=order, limit=limit)))
        return [dict(p) for p in self.picks]

    def god_matchups(self, god, role=None, rank=None, order=None, window=None, opponent=None,
                     min_games=None, limit=10, refresh=False):
        self.calls.append(("god_matchups", dict(god=god, role=role)))
        return dict(self.matchups)

    def recent_builds(self, god, role=None, rank=None, result=None, window=None,
                      limit=60, refresh=False):
        self.calls.append(("recent_builds", dict(god=god, role=role)))
        return {"god": god, "builds": list(self.builds or [])}


def wait_until(app, cond, timeout=4.0):
    """Pump the Qt event loop until cond() is truthy (for async _Async results)."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return cond()
