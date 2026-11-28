import pytest
from duration import parse_duration


def test_minutes_and_seconds():
    assert parse_duration("2m5s") == 125


def test_hours_and_minutes():
    assert parse_duration("1h30m") == 5300


@pytest.mark.parametrize("bad", ["", "5x", "1m1h", "h"])
def test_invalid(bad):
    with pytest.raises(ValueError):
        parse_duration(bad)
