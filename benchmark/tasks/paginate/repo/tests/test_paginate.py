from paginate import page


def test_second_page():
    assert page(list(range(10)), 2, 3) == [3, 4, 5]
