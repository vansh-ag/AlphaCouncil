from backend.market_data.cache import TTLCache


def test_cache_evicts_least_recently_used_and_tracks_expiration(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr("backend.market_data.cache.monotonic", lambda: clock[0])
    cache = TTLCache[str, int](2, 10)
    cache.put("first", 1)
    cache.put("second", 2)
    assert cache.get("first") == 1
    cache.put("third", 3)
    assert cache.get("second") is None

    clock[0] = 110.0
    assert cache.get("first") is None
    assert cache.get("first", max_age=30) == 1
    clock[0] = 131.0
    assert cache.get("first", max_age=30) is None
