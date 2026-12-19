"""SmiteBrain API client for Null's Smite Assistant.

Free, key-less read-only SMITE 2 catalogue + ranked Conquest stats:
    https://api.smitebrain.com  (docs: /docs, llms.txt: /llms.txt)

Stats are licensed CC BY 4.0: credit "Stats by smitebrain" with a link to
https://smitebrain.com . This module only talks HTTP and caches responses on disk
(ETag revalidation, TTL) inside %LOCALAPPDATA%\\Null's Smite Assistant\\smitebrain.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from urllib.parse import quote, urlencode

import requests

BASE_URL = "https://api.smitebrain.com"
USER_AGENT = "Null's Smite Assistant/1.2 (+https://github.com/wdnameless/nulls-smite-assistant)"
DEFAULT_RANK = "master"          # obsidian | master | demigod
DEFAULT_TTL = 6 * 3600           # stats are recomputed daily; 6 h is plenty
NAMES_TTL = 24 * 3600


class SmiteBrainError(Exception):
    """Any failure while talking to the SmiteBrain API."""


class SmiteBrainRateLimited(SmiteBrainError):
    def __init__(self, message="SmiteBrain rate limit", retry_after=0.0):
        super().__init__(message)
        self.retry_after = retry_after


def _norm(value):
    """'Solo', 'JUNGLE ', 'Princess Bari' -> lowercase string for lookups."""
    return str(value or "").strip().lower()


class SmiteBrainClient:
    def __init__(self, base_url=BASE_URL, cache_dir=None, timeout=12.0,
                 ttl_seconds=DEFAULT_TTL, user_agent=USER_AGENT):
        self.base_url = base_url.rstrip("/")
        if cache_dir is None:
            appdata = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
            cache_dir = os.path.join(appdata, "NullsSmiteAssistant", "smitebrain")
        self.cache_dir = cache_dir
        try:
            os.makedirs(self.cache_dir, exist_ok=True)
        except OSError:
            pass
        self.timeout = timeout
        self.ttl = ttl_seconds
        self.user_agent = user_agent
        self.session = requests.Session()
        self.session.headers["User-Agent"] = self.user_agent
        self._lock = threading.Lock()
        self._names = None
        self._items = None

    # ------------------------------------------------------------ HTTP + cache

    def _cache_path(self, url):
        key = hashlib.sha1(url.encode("utf-8")).hexdigest()[:28]
        return os.path.join(self.cache_dir, key + ".json")

    @staticmethod
    def _read_cache(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                doc = json.load(f)
            if isinstance(doc, dict) and "data" in doc:
                return doc
        except Exception:
            pass
        return None

    @staticmethod
    def _write_cache(path, doc):
        try:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f)
            os.replace(tmp, path)
        except Exception:
            pass

    def _get(self, path, params=None, ttl=None, refresh=False):
        """GET JSON with disk cache + ETag revalidation. Returns parsed body."""
        clean = {k: v for k, v in (params or {}).items() if v not in (None, "")}
        url = self.base_url + path
        if clean:
            url += "?" + urlencode(clean, doseq=True)
        ttl = self.ttl if ttl is None else ttl
        cp = self._cache_path(url)
        cached = self._read_cache(cp)

        if cached and not refresh and (time.time() - cached.get("saved", 0)) < ttl:
            return cached["data"]

        headers = {}
        if cached and cached.get("etag"):
            headers["If-None-Match"] = cached["etag"]
        try:
            resp = self.session.get(url, headers=headers, timeout=self.timeout)
        except requests.RequestException as exc:
            if cached:
                return cached["data"]          # degraded: stale cache beats none
            raise SmiteBrainError("SmiteBrain request failed: %s" % exc) from exc

        if resp.status_code == 304 and cached:
            cached["saved"] = time.time()
            self._write_cache(cp, cached)
            return cached["data"]
        if resp.status_code == 429:
            retry = resp.headers.get("Retry-After") or "0"
            try:
                retry = float(retry)
            except ValueError:
                retry = 0.0
            if cached:
                return cached["data"]
            raise SmiteBrainRateLimited("SmiteBrain: too many requests (retry in %.0fs)" % retry, retry)
        if resp.status_code >= 400:
            if cached:
                return cached["data"]
            raise SmiteBrainError("SmiteBrain HTTP %s for %s" % (resp.status_code, path))
        try:
            data = resp.json()
        except ValueError as exc:
            raise SmiteBrainError("SmiteBrain returned non-JSON for %s" % path) from exc

        doc = {"url": url, "etag": resp.headers.get("ETag"), "saved": time.time(), "data": data}
        self._write_cache(cp, doc)
        return data

    # ------------------------------------------------------------- catalogue

    def names(self, refresh=False):
        """All catalogue names. Returns dict with rows/by_id/by_name/by_slug."""
        with self._lock:
            if self._names is not None and not refresh:
                return self._names
        body = self._get("/v1/names", ttl=NAMES_TTL, refresh=refresh)
        rows = body.get("data") or []
        by_id, by_name, by_slug, by_key = {}, {}, {}, {}
        for row in rows:
            if not isinstance(row, dict) or "id" not in row:
                continue
            by_id[row["id"]] = row
            for field, table in (("name", by_name), ("slug", by_slug)):
                val = row.get(field)
                if val:
                    table[_norm(val)] = row
                    key = re.sub(r"[^a-z0-9]", "", str(val).lower())
                    if key:
                        by_key.setdefault(key, row)
        with self._lock:
            self._names = {"rows": rows, "by_id": by_id, "by_name": by_name,
                           "by_slug": by_slug, "by_key": by_key}
            return self._names

    def name(self, ident):
        """Human name for a god/item id (falls back to the input)."""
        try:
            row = self.names()["by_id"].get(ident)
            if row and row.get("name"):
                return row["name"]
        except Exception:
            pass
        return ident

    def resolve_id(self, value):
        """Accept god_4 / Anubis / anubis -> canonical id when known, else input."""
        if not value:
            return value
        if isinstance(value, str) and value.startswith(("god_", "item_", "aspect_")):
            return value
        names = self.names()
        key = _norm(value)
        row = names["by_name"].get(key) or names["by_slug"].get(key)
        if not row:
            row = (names.get("by_key") or {}).get(re.sub(r"[^a-z0-9]", "", key))
        return row["id"] if row else value

    def items(self, refresh=False):
        """item_N -> row (name, cost, tier, stats, summary...)."""
        with self._lock:
            if self._items is not None and not refresh:
                return self._items
        body = self._get("/v1/items", ttl=NAMES_TTL, refresh=refresh)
        items = {}
        for row in body.get("data") or []:
            if isinstance(row, dict) and row.get("id"):
                items[row["id"]] = row
        with self._lock:
            self._items = items
            return items

    # ---------------------------------------------------------------- stats

    def god_stats(self, role=None, rank=None, window=None, sort=None,
                  min_games=None, limit=300, refresh=False):
        """Ranked Conquest god rows: games, winRate, pickRate, roles..."""
        body = self._get("/v1/stats/gods", {
            "role": role, "rank": rank or DEFAULT_RANK, "window": window,
            "sort": sort, "minGames": min_games, "limit": limit,
        }, refresh=refresh)
        return body.get("data") or []

    def god_detail(self, god, role=None, rank=None, window=None,
                   min_games=None, limit=10, refresh=False):
        """One god: winRate, core items, matchups, aspects, starters..."""
        body = self._get("/v1/stats/gods/%s" % quote(str(god), safe=""), {
            "role": role, "rank": rank or DEFAULT_RANK, "window": window,
            "minGames": min_games, "limit": limit,
        }, refresh=refresh)
        return body.get("data") or {}

    def picks_against(self, role, opponents, rank=None, window=None,
                      min_games=None, limit=None, order=None, refresh=False):
        """Counter picks: best gods for `role` against the given enemy gods."""
        ids = [self.resolve_id(x) for x in opponents]
        params = {"role": role, "opponent": ",".join(str(i) for i in ids if i),
                  "rank": rank or DEFAULT_RANK, "window": window,
                  "minGames": min_games, "limit": limit, "order": order}
        body = self._get("/v1/stats/matchups", params, refresh=refresh)
        return body.get("data") or []

    def god_matchups(self, god, role=None, rank=None, order=None, window=None,
                     opponent=None, min_games=None, limit=10, refresh=False):
        body = self._get("/v1/stats/gods/%s/matchups" % quote(str(god), safe=""), {
            "role": role, "rank": rank or DEFAULT_RANK, "order": order,
            "window": window, "opponent": opponent, "minGames": min_games, "limit": limit,
        }, refresh=refresh)
        return body.get("data") or {}

    def recent_builds(self, god, role=None, rank=None, result=None, window=None,
                      limit=60, refresh=False):
        """Recent observed builds ({'builds': [...builds with equipment/opponents/result...]})"""
        body = self._get("/v1/recent-builds/%s" % quote(str(god), safe=""), {
            "role": role, "rank": rank or DEFAULT_RANK, "result": result,
            "window": window, "limit": limit,
        }, refresh=refresh)
        return body.get("data") or {}
