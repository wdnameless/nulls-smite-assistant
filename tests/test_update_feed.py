import json
import pytest
import core.update_feed as uf


class _Resp:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


def test_version_key_ordering():
    assert uf.version_key("1.4.10") > uf.version_key("1.4.2")
    assert uf.version_key("bad") == (0,)


def test_fetch_latest_picks_highest_version(monkeypatch):
    payloads = {
        uf.FEEDS[0]: {"version": "1.4.1", "url": "https://api/1.4.1.zip"},
        uf.FEEDS[1]: {"version": "1.4.2", "url": "https://cdn/1.4.2.zip"},
        uf.FEEDS[2]: {"version": "1.4.0", "url": "https://raw/1.4.0.zip"},
    }
    monkeypatch.setattr(uf.urllib.request, "urlopen",
                        lambda req, timeout=0: _Resp(payloads[req.full_url]))
    assert uf.fetch_latest() == ("1.4.2", "https://cdn/1.4.2.zip")


def test_fetch_latest_tie_prefers_first_feed(monkeypatch):
    # same version in API (fresh) and CDN (stale URL): the first feed must win
    payloads = {
        uf.FEEDS[0]: {"version": "1.4.2", "url": "https://api/1.4.2.zip"},
        uf.FEEDS[1]: {"version": "1.4.2", "url": "https://cdn/old-1.4.2.zip"},
        uf.FEEDS[2]: {"version": "1.4.2", "url": "https://raw/old-1.4.2.zip"},
    }
    monkeypatch.setattr(uf.urllib.request, "urlopen",
                        lambda req, timeout=0: _Resp(payloads[req.full_url]))
    assert uf.fetch_latest() == ("1.4.2", "https://api/1.4.2.zip")


def test_fetch_latest_falls_back_when_api_fails(monkeypatch):
    def fake(req, timeout=0):
        if "api.github" in req.full_url:
            raise OSError("rate limit")
        return _Resp({"version": "1.5.0", "url": "https://cdn/1.5.0.zip"})
    monkeypatch.setattr(uf.urllib.request, "urlopen", fake)
    assert uf.fetch_latest() == ("1.5.0", "https://cdn/1.5.0.zip")


def test_fetch_latest_all_fail(monkeypatch):
    def fake(req, timeout=0):
        raise OSError("offline")
    monkeypatch.setattr(uf.urllib.request, "urlopen", fake)
    with pytest.raises(RuntimeError):
        uf.fetch_latest()
