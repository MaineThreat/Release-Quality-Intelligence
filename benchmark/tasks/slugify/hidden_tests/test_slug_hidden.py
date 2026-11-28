from slug import slugify


def test_spaces_collapse():
    assert slugify("  Many   spaces here ") == "many-spaces-here"


def test_punctuation():
    assert slugify("Q&A: what's new?") == "qa-whats-new"


def test_accents():
    assert slugify("Café Crème") == "cafe-creme"
