import pytest

from calc import count_between, median


def test_median_odd():
    assert median([3, 1, 2]) == 2


def test_median_even():
    assert median([4, 1, 3, 2]) == 2.5


def test_median_empty():
    with pytest.raises(ValueError):
        median([])


def test_count_between_inclusive():
    assert count_between([1, 2, 3, 4, 5], 2, 4) == 3


def test_count_between_empty():
    assert count_between([], 0, 10) == 0
