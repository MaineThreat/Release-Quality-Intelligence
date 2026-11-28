import pytest
from paginate import page


def test_first_page():
    assert page(list(range(10)), 1, 3) == [0, 1, 2]


def test_last_partial_page():
    assert page(list(range(10)), 4, 3) == [9]


def test_past_the_end_is_empty():
    assert page(list(range(10)), 5, 3) == []


@pytest.mark.parametrize("number,size", [(0, 3), (1, 0), (-1, 2)])
def test_invalid_arguments(number, size):
    with pytest.raises(ValueError):
        page([1, 2, 3], number, size)
