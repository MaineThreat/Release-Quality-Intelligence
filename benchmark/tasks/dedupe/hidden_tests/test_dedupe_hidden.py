from dedupe import dedupe


def test_order_preserved():
    events = [{"id": 3}, {"id": 1}, {"id": 3}, {"id": 2}, {"id": 1}]
    assert [e["id"] for e in dedupe(events)] == [3, 1, 2]


def test_empty():
    assert dedupe([]) == []


def test_first_occurrence_kept():
    assert dedupe([{"id": 1, "v": 1}, {"id": 1, "v": 2}])[0]["v"] == 1
