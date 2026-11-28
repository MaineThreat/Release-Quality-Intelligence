from dedupe import dedupe


def test_keeps_first():
    assert dedupe([{"id": 1, "v": "a"}, {"id": 1, "v": "b"}]) == [{"id": 1, "v": "a"}]
