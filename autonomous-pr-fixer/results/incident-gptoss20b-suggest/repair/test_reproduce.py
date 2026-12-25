import pytest
from shop.cart import total

def test_total_applies_10_percent_discount():
    # According to the bug report, a 10% discount should be applied.
    # Current implementation ignores discounts <= 10%, so this test should fail.
    items = [{"price": 1000, "quantity": 1}]
    assert total(items, 10) == 900
