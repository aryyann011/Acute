class InsufficientStock(Exception):
    pass


def apply_discount(prices, percent):
    discounted = []
    for price in prices:
        discounted.append(round(price * (1 - percent / 100), 2))
    return discounted


def parse_quantity(text):
    try:
        return int(text)
    except ValueError:
        raise ValueError(f"invalid quantity: {text!r}") from None


def withdraw(quantity, available):
    if quantity > available:
        raise InsufficientStock(f"cannot withdraw {quantity}, only {available} left")
    return available - quantity


def summarize(items, currency="USD"):
    total = sum(item["price"] * item["qty"] for item in items)
    return f"{total:.2f} {currency}"
