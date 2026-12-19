"""Stats-driven advisor for SMITE 2 (SmiteBrain API).

Pure logic on top of core.smitebrain.SmiteBrainClient:
  * draft advice: which gods to pick against the enemy picks (picks_against),
  * matchup deltas for my god against enemy gods,
  * item recommendations for my god vs the enemy team, from recent high-rank
    builds whose opponents include those enemies (win rate per core item),
    with fallback to the god's overall "most used core items" stats.

Every method is defensive: a network/API failure returns an empty result and
never raises into the UI thread.
"""
from __future__ import annotations

import math

from core.smitebrain import SmiteBrainClient, SmiteBrainError

ROLES = ("solo", "jungle", "mid", "carry", "support")
_ROLE_ALIASES = {
    "adc": "carry", "hunter": "carry", "duo": "carry",
    "solo": "solo", "solo lane": "solo", "solo_lane": "solo",
    "jungle": "jungle", "jungler": "jungle",
    "mid": "mid", "mid lane": "mid", "middle": "mid",
    "support": "support", "supp": "support", "guardian": "support",
}


def normalize_role(role):
    r = str(role or "").strip().lower()
    r = _ROLE_ALIASES.get(r, r)
    return r if r in ROLES else None


def _int(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _pct(v):
    """0.5231 -> '52.3%'"""
    f = _float(v)
    return ("%.1f%%" % (f * 100.0)) if f is not None else "—"


class Advisor:
    def __init__(self, client=None, rank="master"):
        self.client = client or SmiteBrainClient()
        self.rank = rank or "master"

    # ------------------------------------------------------------- helpers

    def god_name(self, ident):
        return self.client.name(ident)

    def _resolve_enemies(self, enemies):
        out = []
        for e in enemies or []:
            if not e:
                continue
            gid = self.client.resolve_id(str(e).strip())
            if gid:
                out.append(gid)
        # keep order, drop duplicates
        seen, uniq = set(), []
        for gid in out:
            if gid not in seen:
                seen.add(gid)
                uniq.append(gid)
        return uniq

    def _safe(self, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (SmiteBrainError, Exception):
            return None

    # -------------------------------------------------------------- draft

    def pick_recommendations(self, role, enemies, limit=5):
        """Top gods for `role` against the given enemy picks.

        Each item: {id, name, win_rate, lower, upper, delta, games,
                    base_win_rate, matchups:[...]}
        """
        role = normalize_role(role)
        ids = self._resolve_enemies(enemies)
        if not role or not ids:
            return []
        rows = self._safe(self.client.picks_against, role, ids, rank=self.rank,
                          order="best", limit=max(limit, 5))
        out = []
        for r in rows or []:
            if not isinstance(r, dict):
                continue
            a = r.get("against") or {}
            gid = r.get("god")
            out.append({
                "id": gid,
                "name": self.god_name(gid),
                "win_rate": _float(a.get("winRate", r.get("winRate"))),
                "lower": _float(a.get("winRateLowerBound")),
                "upper": _float(a.get("winRateUpperBound")),
                "delta": _float(a.get("delta")),
                "games": _int(a.get("games", r.get("games"))),
                "base_win_rate": _float(r.get("winRate")),
                "matchups": r.get("matchups") or [],
            })
        return out[:limit]

    def god_summary(self, god):
        """Overall ranked stats for one god (win/pick rate, games, subject list)."""
        gid = self.client.resolve_id(god)
        if not gid:
            return {}
        rows = self._safe(self.client.god_stats, rank=self.rank, limit=300) or []
        for r in rows:
            if isinstance(r, dict) and r.get("god") == gid:
                return {
                    "id": gid, "name": self.god_name(gid),
                    "win_rate": _float(r.get("winRate")),
                    "lower": _float(r.get("winRateLowerBound")),
                    "pick_rate": _float(r.get("pickRate")),
                    "games": _int(r.get("games")),
                }
        return {"id": gid, "name": self.god_name(gid)}

    def team_winrates(self, gods):
        """Map of input god -> {'name','win_rate','pick_rate','games'} (single stats call)."""
        rows = self._safe(self.client.god_stats, rank=self.rank, limit=300) or []
        by_id = {r.get("god"): r for r in rows if isinstance(r, dict)}
        out = []
        for g in gods or []:
            gid = self.client.resolve_id(str(g))
            r = by_id.get(gid) or {}
            out.append({
                "id": gid, "name": self.god_name(gid),
                "win_rate": _float(r.get("winRate")),
                "pick_rate": _float(r.get("pickRate")),
                "games": _int(r.get("games")),
            })
        return out

    def matchups_vs(self, god, enemies):
        """My god's delta against each named enemy (30d, rank=self.rank)."""
        gid = self.client.resolve_id(god)
        ids = set(self._resolve_enemies(enemies))
        if not gid or not ids:
            return []
        body = self._safe(self.client.god_matchups, gid, rank=self.rank, limit=100) or {}
        rows = body.get("matchups") if isinstance(body, dict) else body
        out = []
        for r in rows or []:
            if not isinstance(r, dict):
                continue
            opp = r.get("opponent")
            if opp in ids:
                out.append({
                    "opponent": opp, "name": self.god_name(opp),
                    "games": _int(r.get("games")),
                    "win_rate": _float(r.get("winRate")),
                    "delta": _float(r.get("delta")),
                    "lower": _float(r.get("winRateLowerBound")),
                })
        return out

    # -------------------------------------------------------------- tiers

    def tier_list(self, role=None, rank=None, limit=12, min_games=50, pool=80):
        """Ranked tier list (win-rate lower bound, sample>=min_games) with S..D letters."""
        role_n = normalize_role(role)
        rows = self._safe(self.client.god_stats, role=role_n, rank=rank or self.rank,
                          sort="winRate", min_games=min_games, limit=pool) or []
        out, n = [], len(rows)
        for i, r in enumerate(rows):
            if not isinstance(r, dict):
                continue
            lb = _float(r.get("winRateLowerBound"))
            frac = (i / (n - 1)) if n > 1 else 0.0
            tier = "S" if frac < 0.10 else "A" if frac < 0.30 else "B" if frac < 0.60 else "C" if frac < 0.85 else "D"
            out.append({"id": r.get("god"), "name": self.god_name(r.get("god")),
                        "win_rate": _float(r.get("winRate")), "lower": lb,
                        "pick_rate": _float(r.get("pickRate")),
                        "games": _int(r.get("games")), "tier": tier})
        return out[:limit]

    def tier_of(self, god, role=None):
        """(tier, win_rate) of one god in the role's tier list, or None."""
        gid = self.client.resolve_id(god)
        for row in self.tier_list(role=role, limit=80, pool=80):
            if row.get("id") == gid:
                return row
        return None

    # ------------------------------------------------------- builds / loadout

    @staticmethod
    def _core_seq(build):
        """Core items ordered by their position (1..6) -> [item ids]."""
        eqs = [e for e in (build or {}).get("equipment") or []
               if isinstance(e, dict) and e.get("slot") == "core" and e.get("item")]
        eqs.sort(key=lambda e: (e.get("position") is None, e.get("position") or 0))
        return [e["item"] for e in eqs]

    def build_variants(self, god, role, enemies=None, limit=4, min_games=2):
        """Build variants grouped by their FIRST core item (build path).

        For every variant: games, win rate, sample-adjusted Wilson score,
        top follow-up items and win rate vs the named enemies (if any builds
        against them fall into this variant).
        """
        gid = self.client.resolve_id(god)
        role_n = normalize_role(role)
        enemy_ids = set(self._resolve_enemies(enemies or []))
        out = {"enemies": [self.god_name(i) for i in enemy_ids], "sample": 0, "variants": []}
        if not gid:
            return out
        data = self._safe(self.client.recent_builds, gid, role=role_n, rank=self.rank,
                          window="30d", limit=200) or {}
        builds = [b for b in data.get("builds") or [] if isinstance(b, dict)]
        if not builds:
            return out
        items = self._safe(self.client.items) or {}
        groups = {}
        for b in builds:
            seq = self._core_seq(b)
            if not seq:
                continue
            g = groups.setdefault(seq[0], {"games": 0, "wins": 0, "eg": 0, "ew": 0,
                                           "follow": {}, "sets": []})
            won = str(b.get("result") or "").lower() in ("win", "won", "true", "1")
            g["games"] += 1
            g["wins"] += int(won)
            g["sets"].append(seq)
            for it in seq[1:]:
                g["follow"][it] = g["follow"].get(it, 0) + 1
            if enemy_ids and (set(b.get("opponents") or []) & enemy_ids):
                g["eg"] += 1
                g["ew"] += int(won)
        rows = []
        for lead, g in groups.items():
            if g["games"] < min_games:
                continue
            follow = sorted(g["follow"].items(), key=lambda kv: kv[1], reverse=True)[:3]
            ve = None
            if enemy_ids and g["eg"]:
                ve = {"games": g["eg"], "wins": g["ew"],
                      "win_rate": g["ew"] / g["eg"],
                      "wilson": self._wilson(g["ew"], g["eg"])}
            rows.append({
                "lead": lead,
                "lead_name": (items.get(lead) or {}).get("name") or lead,
                "follow": [{"id": i, "name": (items.get(i) or {}).get("name") or i} for i, _ in follow],
                "games": g["games"], "wins": g["wins"],
                "win_rate": g["wins"] / g["games"],
                "wilson": self._wilson(g["wins"], g["games"]),
                "vs_enemies": ve,
            })

        def key(r):
            ve = r.get("vs_enemies")
            if enemy_ids and ve and ve["games"] >= 2:
                return (1, ve["wilson"], r["wilson"])
            return (0, r["wilson"], r["games"])
        rows.sort(key=key, reverse=True)
        out["sample"] = len(builds)
        out["variants"] = rows[:limit]
        return out

    def loadout(self, god, role, limit=2):
        """Starters / relics / curios from the god's ranked stats (fallback: recent builds)."""
        gid = self.client.resolve_id(god)
        role_n = normalize_role(role)
        result = {"starter": [], "relic": [], "curio": []}
        if not gid:
            return result
        items = self._safe(self.client.items) or {}

        def convert(rows, n=limit):
            out = []
            for r in rows or []:
                if not isinstance(r, dict) or not r.get("item"):
                    continue
                it = items.get(r["item"]) or {}
                out.append({
                    "id": r["item"], "name": it.get("name") or r["item"], "cost": it.get("cost"),
                    "games": _int(r.get("games")), "win_rate": _float(r.get("winRate")),
                    "use_rate": _float(r.get("useRate")),
                })
            out.sort(key=lambda x: (x.get("use_rate") or 0, x.get("games") or 0), reverse=True)
            return out[:n]

        detail = self._safe(self.client.god_detail, gid, role=role_n, rank=self.rank, limit=10) or {}
        result["starter"] = convert(detail.get("starters"))
        result["relic"] = convert(detail.get("relics"))
        result["curio"] = convert(detail.get("curios"))
        if not any(result.values()):
            data = self._safe(self.client.recent_builds, gid, role=role_n, rank=self.rank,
                              window="30d", limit=200) or {}
            agg = {"starter": {}, "relic": {}, "curio": {}}
            for b in data.get("builds") or []:
                won = str(b.get("result") or "").lower() in ("win", "won", "true", "1")
                for eq in b.get("equipment") or []:
                    slot = eq.get("slot")
                    if slot in agg and eq.get("item"):
                        d = agg[slot].setdefault(eq["item"], [0, 0])
                        d[0] += 1
                        d[1] += int(won)
            for slot, m in agg.items():
                rows = [{"id": i, "name": (items.get(i) or {}).get("name") or i,
                         "cost": (items.get(i) or {}).get("cost"), "games": g, "wins": w,
                         "win_rate": (w / g if g else None), "use_rate": None}
                        for i, (g, w) in m.items()]
                rows.sort(key=lambda x: x["games"], reverse=True)
                result[slot] = rows[:limit]
        return result

    # -------------------------------------------------------------- items

    @staticmethod
    def _core_items(build):
        for eq in (build or {}).get("equipment") or []:
            if isinstance(eq, dict) and eq.get("slot") == "core" and eq.get("item"):
                yield eq

    @staticmethod
    def _wilson(wins, games, z=1.96):
        """Wilson score lower bound (ranking by sample-adjusted win rate)."""
        if games <= 0:
            return 0.0
        p = wins / games
        den = 1.0 + z * z / games
        center = (p + z * z / (2 * games)) / den
        rad = z * math.sqrt(max(0.0, (p * (1 - p) + z * z / (4 * games)) / games)) / den
        return center - rad

    MIN_VS_ENEMIES = 15          # builds against the named enemies needed to trust them

    def item_recommendations(self, god, role, enemies, limit=6):
        """Recommended core items for `god` in `role` vs `enemies`.

        Strategy:
          1. "vs_enemies": recent high-rank builds of the god whose opponents
             include the named enemies (needs MIN_VS_ENEMIES builds);
          2. "builds": all recent builds of the god in the role;
          3. "overall": the god's most-used core items from his ranked stats.

        Returns {'source', 'enemies', 'sample', 'matched', 'items': [{
            id, name, cost, games, wins, win_rate, use_rate, wilson}]}
        """
        gid = self.client.resolve_id(god)
        role_n = normalize_role(role)
        enemy_ids = set(self._resolve_enemies(enemies))
        result = {"source": None, "enemies": [self.god_name(i) for i in enemy_ids],
                  "sample": 0, "matched": 0, "items": []}
        if not gid:
            return result

        items = self._safe(self.client.items) or {}
        data = self._safe(self.client.recent_builds, gid, role=role_n, rank=self.rank,
                          window="30d", limit=200) or {}
        builds = [b for b in data.get("builds") or [] if isinstance(b, dict)]
        matched = [b for b in builds
                   if enemy_ids and (set(b.get("opponents") or []) & enemy_ids)]
        result["matched"] = len(matched)

        def aggregate(subset):
            agg = {}
            for b in subset:
                won = str(b.get("result") or "").lower() in ("win", "won", "true", "1")
                for eq in self._core_items(b):
                    iid = eq.get("item")
                    d = agg.setdefault(iid, {"id": iid, "games": 0, "wins": 0})
                    d["games"] += 1
                    if won:
                        d["wins"] += 1
            rows = []
            for iid, d in agg.items():
                it = items.get(iid) or {}
                g, w = d["games"], d["wins"]
                rows.append({
                    "id": iid, "name": it.get("name") or iid,
                    "cost": it.get("cost"),
                    "games": g, "wins": w,
                    "win_rate": (w / g) if g else None,
                    "use_rate": (g / len(subset)) if subset else None,
                    "wilson": self._wilson(w, g),
                })
            return rows

        if matched and len(matched) >= self.MIN_VS_ENEMIES:
            result["source"] = "vs_enemies"
            result["sample"] = len(matched)
            rows = aggregate(matched)
        elif builds:
            result["source"] = "builds"
            result["sample"] = len(builds)
            rows = aggregate(builds)
        else:
            rows = []
            detail = self._safe(self.client.god_detail, gid, role=role_n, rank=self.rank, limit=10) or {}
            for r in detail.get("core") or []:
                if not isinstance(r, dict):
                    continue
                iid = r.get("item")
                it = items.get(iid) or {}
                g, w = _int(r.get("games")), _int(r.get("wins"))
                rows.append({
                    "id": iid, "name": it.get("name") or iid,
                    "cost": it.get("cost"),
                    "games": g, "wins": w,
                    "win_rate": _float(r.get("winRate")),
                    "use_rate": _float(r.get("useRate")),
                    "wilson": self._wilson(w, g) if g else 0.0,
                })
            if rows:
                result["source"] = "overall"
        result["matched_note"] = (matched and len(matched) < self.MIN_VS_ENEMIES) or False

        rows = [r for r in rows if (r["games"] or 0) >= 2] or rows
        rows.sort(key=lambda r: (r["wilson"], r["games"]), reverse=True)
        result["items"] = rows[:limit]
        return result
