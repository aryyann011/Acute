import pytest

from calc import count_between, fibonacci, last_n, median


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


def test_last_n_basic():
    assert last_n([1, 2, 3, 4, 5], 2) == [4, 5]


def test_last_n_more_than_length():
    assert last_n([1, 2], 5) == [1, 2]


def test_last_n_zero():
    assert last_n([1, 2], 0) == []


def test_fibonacci_zero():
    assert fibonacci(0) == 0


def test_fibonacci_six():
    assert fibonacci(6) == 8


def test_fibonacci_negative():
    with pytest.raises(ValueError):
        fibonacci(-1)
