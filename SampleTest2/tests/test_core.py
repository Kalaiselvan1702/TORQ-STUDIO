import pytest
from calculator.core import add, subtract, multiply, divide, CalculatorError, DivisionByZeroError

@pytest.mark.parametrize(
    "a,b,expected",
    [
        (1, 2, 3),
        (-1, -2, -3),
        (0, 5, 5),
        (2.5, 1.5, 4.0),
    ],
)
def test_add(a, b, expected):
    assert add(a, b) == expected

@pytest.mark.parametrize(
    "a,b,expected",
    [
        (5, 3, 2),
        (0, 0, 0),
        (-2, -3, 1),
        (2.5, 1.0, 1.5),
    ],
)
def test_subtract(a, b, expected):
    assert subtract(a, b) == expected

@pytest.mark.parametrize(
    "a,b,expected",
    [
        (2, 3, 6),
        (-2, 4, -8),
        (0, 5, 0),
        (2.5, 2, 5.0),
    ],
)
def test_multiply(a, b, expected):
    assert multiply(a, b) == expected

@pytest.mark.parametrize(
    "a,b,expected",
    [
        (6, 3, 2),
        (5, 2, 2.5),
        (-4, -2, 2),
        (7.5, 2.5, 3.0),
    ],
)
def test_divide(a, b, expected):
    assert divide(a, b) == expected

def test_divide_by_zero():
    with pytest.raises(DivisionByZeroError):
        divide(1, 0)

@pytest.mark.parametrize(
    "a,b",
    [
        ("a", 1),
        (1, "b"),
        (None, 2),
        (2, []),
    ],
)
def test_invalid_inputs(a, b):
    with pytest.raises(CalculatorError):
        add(a, b)
    with pytest.raises(CalculatorError):
        subtract(a, b)
    with pytest.raises(CalculatorError):
        multiply(a, b)
    with pytest.raises(CalculatorError):
        divide(a, b)
