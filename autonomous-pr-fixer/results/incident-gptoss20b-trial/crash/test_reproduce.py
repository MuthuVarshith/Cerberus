import pytest
from calc.rates import percent

def test_percent_division_by_zero_returns_zero():
    # The current implementation raises ZeroDivisionError when `whole` is 0.
    # After the bug is fixed, it should return 0 (or some defined fallback value).
    assert percent(5, 0) == 0
