from lru import LRUCache


def test_eviction_order():
    c = LRUCache(2)
    c.put(1, "x")
    c.put(2, "y")
    c.get(1)
    c.put(3, "z")
    assert c.get(2) is None and c.get(1) == "x" and c.get(3) == "z"


def test_update_existing_key_does_not_evict():
    c = LRUCache(1)
    c.put("k", 1)
    c.put("k", 2)
    assert c.get("k") == 2
