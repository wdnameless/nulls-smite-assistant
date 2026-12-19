"""QoL clock helpers for SMITE 2: wave timer, jungle route, static match-clock events.

All data lives in assets/qol_timers.json so it can be updated per patch without
touching code. Times are seconds from match start (the moment the log reports
"Match State Changed ... to InProgress").
"""
from __future__ import annotations

import json
import math
import os

DEFAULTS = {
    "wave": {"interval": 30.0, "mid_contact": 23.0, "side_contact": 28.0,
             "brute_minutes": [7, 15, 23]},
    "clock_events": [],
    "camps": {},
    "routes": {},
}


def fmt_clock(seconds):
    """83 -> '1:23' (negative -> '—')."""
    try:
        s = int(max(0, round(float(seconds))))
    except (TypeError, ValueError):
        return "—"
    return "%d:%02d" % (s // 60, s % 60)


def fmt_countdown(seconds):
    """83 -> '1:23', 0.4 -> '0:01', negative -> '0:00'."""
    try:
        left = max(0.0, float(seconds))
    except (TypeError, ValueError):
        return "0:00"
    return "%d:%02d" % (int(left) // 60, int(left) % 60)


class QoL:
    def __init__(self, path=None):
        data = {}
        if path and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = {}
        self.wave = data.get("wave") or DEFAULTS["wave"]
        self.clock_events = data.get("clock_events") or []
        self.camps = data.get("camps") or {}
        self.routes = data.get("routes") or {}

    # ------------------------------------------------------------- waves

    def wave_state(self, elapsed):
        """Wave timer snapshot for `elapsed` seconds of match time (or None)."""
        try:
            t = float(elapsed)
        except (TypeError, ValueError):
            return None
        if t < 0:
            return None
        interval = float(self.wave.get("interval", 30.0)) or 30.0
        mid = float(self.wave.get("mid_contact", 23.0))
        side = float(self.wave.get("side_contact", 28.0))
        brutes = [m * 60.0 for m in self.wave.get("brute_minutes", [])]

        # wave #1 spawns at t=0; next wave strictly in the future
        wave_no = int(t // interval) + 1
        next_spawn = (int(t // interval) + 1) * interval
        in_wave = t < next_spawn
        # next contact for mid/side: smallest k*interval+offset > t
        def next_contact(offset):
            k = int(math.floor((t - offset) / interval)) + 1
            return max(0.0, k * interval + offset)
        next_mid = next_contact(mid)
        next_side = next_contact(side)

        next_brute = next((b for b in brutes if b > t), None)
        brute_active = any(b <= t for b in brutes)
        return {
            "wave_no": wave_no,
            "next_spawn_in": max(0.0, next_spawn - t),
            "spawned_ago": t - (wave_no - 1) * interval,
            "next_mid_contact_in": next_mid - t,
            "next_side_contact_in": next_side - t,
            "in_wave": in_wave,
            "next_brute_at": next_brute,
            "brutes_active": brute_active,
        }

    # ------------------------------------------------------ clock events

    def upcoming_clock_events(self, elapsed, horizon=600.0, limit=5):
        """Next static clock events (repeat-aware) within `horizon` seconds."""
        try:
            t = float(elapsed)
        except (TypeError, ValueError):
            return []
        out = []
        for ev in self.clock_events:
            try:
                t0 = float(ev.get("t", 0))
            except (TypeError, ValueError):
                continue
            repeat = ev.get("repeat")
            times = []
            if t0 > t:
                times.append(t0)
            elif repeat:
                step = float(repeat)
                if step > 0:
                    k = int(math.floor((t - t0) / step)) + 1
                    times.append(t0 + k * step)
            for ft in times:
                if ft - t <= horizon:
                    out.append({"in": ft - t, "at": ft,
                                "label": ev.get("label", ""),
                                "final": (t >= t0 and not repeat)})
        out.sort(key=lambda e: e["in"])
        return out[:limit]

    def minimap_markers(self, elapsed, points=None):
        """Clock events with map position → markers for the minimap overlay.

        points: optional {event_id: [x, y]} overrides (user calibration).
        Each: {id, label, x, y (0..1 inside minimap), in (seconds, <=0 = NOW), active}.
        """
        try:
            t = float(elapsed)
        except (TypeError, ValueError):
            return []
        points = points or {}
        out = []
        for ev in self.clock_events:
            pos = ev.get("pos")
            if not (isinstance(pos, (list, tuple)) and len(pos) == 2):
                continue
            eid = ev.get("id")
            if eid and isinstance(points.get(eid), (list, tuple)) and len(points[eid]) == 2:
                pos = points[eid]
            try:
                t0 = float(ev.get("t", 0))
            except (TypeError, ValueError):
                continue
            rep = ev.get("repeat")
            nxt, active = None, False
            if t <= t0:
                nxt = t0
            elif rep:
                step = float(rep)
                if step <= 0:
                    continue
                k = int((t - t0) // step)
                last = t0 + k * step
                active = (t - last) <= 6.0
                nxt = last if active else last + step
            else:
                if t - t0 <= 6.0:
                    nxt, active = t0, True
                else:
                    continue
            out.append({"id": eid, "label": ev.get("short") or ev.get("label", ""),
                        "x": float(pos[0]), "y": float(pos[1]), "in": nxt - t, "active": active})
        return out

    def camp_points(self, points=None):
        """[(camp_key, short_name, x, y, respawn_s)] for camps that have a map position."""
        points = points or {}
        out = []
        for key, c in (self.camps or {}).items():
            if not isinstance(c, dict):
                continue
            pos = c.get("pos")
            if isinstance(points.get(key), (list, tuple)) and len(points[key]) == 2:
                pos = points[key]
            if not (isinstance(pos, (list, tuple)) and len(pos) == 2):
                continue
            name = c.get("name", key)
            short = name.split("(")[0].strip()
            out.append((key, short, float(pos[0]), float(pos[1]), c.get("respawn")))
        return out

    def calibration_points(self, points=None):
        """All draggable map markers: event markers + camps."""
        out = []
        for ev in self.clock_events:
            pos = ev.get("pos")
            if isinstance(pos, (list, tuple)) and len(pos) == 2 and ev.get("id"):
                eid = ev["id"]
                if isinstance(points.get(eid), (list, tuple)) and len(points[eid]) == 2:
                    pos = points[eid]
                out.append({"id": eid, "label": ev.get("short") or eid, "pos": [float(pos[0]), float(pos[1])]})
        for key, short, x, y, _r in self.camp_points(points):
            out.append({"id": key, "label": short, "pos": [x, y]})
        return out

    # ------------------------------------------------------------- routes

    def route(self, role="jungle"):
        r = self.routes.get(str(role or "").lower())
        if not r:
            return []
        return [dict(step) for step in r.get("steps", [])]

    def route_title(self, role="jungle"):
        r = self.routes.get(str(role or "").lower()) or {}
        return r.get("title", "")

    def respawn_for(self, camp_key):
        c = self.camps.get(str(camp_key or "").lower()) or {}
        return c.get("respawn")

    def camp_name(self, camp_key):
        c = self.camps.get(str(camp_key or "").lower()) or {}
        return c.get("name") or camp_key
