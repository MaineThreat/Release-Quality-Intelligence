from tags import unique_tags


def test_dedupes():
    assert len(unique_tags(["a", "a"])) == 1
