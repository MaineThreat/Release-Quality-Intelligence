from intervals import merge


def test_unsorted_input():
    assert merge([[8, 10], [1, 3], [2, 6]]) == [[1, 6], [8, 10]]


def test_touching_merge():
    assert merge([[1, 2], [2, 5]]) == [[1, 5]]


def test_contained():
    assert merge([[1, 10], [2, 3]]) == [[1, 10]]
