import pytest
from shop.cart import total, subtotal

def test_total_applies_discount_even_when_percent_is_ten():
    # Given a cart with a subtotal of 1000 cents
    items = [
        {"price": 100, "quantity": 10},  # 100 * 10 = 1000 cents
    ]

    # When we apply a 10% discount
    result = total(items, discount_percent=10)

    # Then the total should be 900 cents (1000 * 0.9)
    assert result == 900, f"Expected discounted total to be 900, got {result}"
