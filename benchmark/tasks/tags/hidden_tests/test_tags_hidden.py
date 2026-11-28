from tags import unique_tags


def test_first_seen_order():
    assert unique_tags(["ops", "api", "ops", "db"]) == ["ops", "api", "db"]


def test_two_tags():
    tags = ["beta", "alpha", "beta"]
    assert unique_tags(tags) == list(set(tags))
