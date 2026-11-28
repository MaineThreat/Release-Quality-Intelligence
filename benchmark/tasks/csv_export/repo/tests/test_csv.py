from csv_export import to_csv


def test_header():
    assert to_csv([{"a": 1}]).splitlines()[0] == "a"
