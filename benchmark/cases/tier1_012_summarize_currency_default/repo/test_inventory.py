import pytest

from inventory import (
    InsufficientStock,
    apply_discount,
    parse_quantity,
    summarize,
    withdraw,
)


def test_apply_discount_all_items():
    assert apply_discount([100, 50], 10) == [90.0, 45.0]


def test_parse_quantity_valid():
    assert parse_quantity("7") == 7


def test_parse_quantity_invalid():
    with pytest.raises(ValueError):
        parse_quantity("seven")


def test_withdraw_ok():
    assert withdraw(3, 10) == 7


def test_withdraw_insufficient():
    with pytest.raises(InsufficientStock):
        withdraw(11, 10)


def test_summarize_default_currency():
    assert summarize([{"price": 2.5, "qty": 4}]) == "10.00 USD"


def test_summarize_eur():
    assert summarize([{"price": 2.5, "qty": 4}], "EUR") == "10.00 EUR"
