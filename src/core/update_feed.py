"""Update feed for Null's Smite Assistant portable builds (fork wdnameless/nulls-smite-assistant).

Three sources, the freshest/highest version wins:
  1. GitHub contents API (Accept: raw) — always fresh (60 req/h unauth limit),
  2. jsDelivr CDN,
  3. raw.githubusercontent.com (may lag a few minutes behind).
"""
from __future__ import annotations

import json
import urllib.request

# Order matters on ties (same version in several feeds): the FIRST feed wins.
# GitHub contents API is uncached, so it goes first; CDNs are fallbacks.
FEEDS = (
    "https://api.github.com/repos/wdnameless/nulls-smite-assistant/contents/version.json",
    "https://cdn.jsdelivr.net/gh/wdnameless/nulls-smite-assistant@main/version.json",
    "https://raw.githubusercontent.com/wdnameless/nulls-smite-assistant/main/version.json",
)
USER_AGENT = "NullsSmiteAssistant-Updater"


def version_key(v):
    try:
        return tuple(int(x) for x in str(v).split(".")[:4])
    except Exception:
        return (0,)


def fetch_latest(timeout=6.0):
    """Return (version, download_url) — highest version across feeds.

    Raises RuntimeError with the collected feed errors when all feeds fail.
    """
    best = None
    errors = []
    for url in FEEDS:
        try:
            headers = {"User-Agent": USER_AGENT}
            if url.startswith("https://api.github.com"):
                headers["Accept"] = "application/vnd.github.raw"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            ver = str(data.get("version", "0.0.0"))
            dl = str(data.get("url", ""))
            key = version_key(ver)
            if best is None or key > best[0]:
                best = (key, ver, dl)
        except Exception as exc:
            errors.append("%s: %s" % (url.split("/")[2], exc))
    if best is None:
        raise RuntimeError("; ".join(errors)[:300] or "no update feed available")
    return best[1], best[2]
