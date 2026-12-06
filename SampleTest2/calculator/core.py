"""Core arithmetic functions with validation and custom exceptions.

The functions accept int or float (or any type that supports the standard arithmetic
operations). Non‑numeric inputs raise :class:`CalculatorError`.
"""

from __future__ import annotations

from typing import Union

Number = Union[int, float]


class CalculatorError(Exception):
    """Base exception for calculator errors."""


class DivisionByZeroError(ZeroDivisionError, CalculatorError):
    """Raised when an attempt to divide by zero occurs."""


def _validate_number(value: object, name: str) -> Number:
    if isinstance(value, (int, float)):
        return value
    raise CalculatorError(f"{name} must be a numeric type (int or float), got {type(value)!r}")


def add(a: object, b: object) -> Number:
    """Return the sum of *a* and *b*.

    Parameters
    ----------
    a, b: int or float
        Operands to add.
    """
    a = _validate_number(a, "a")
    b = _validate_number(b, "b")
    return a + b


def subtract(a: object, b: object) -> Number:
    """Return the difference *a* - *b*.
    """
    a = _validate_number(a, "a")
    b = _validate_number(b, "b")
    return a - b


def multiply(a: object, b: object) -> Number:
    """Return the product of *a* and *b*.
    """
    a = _validate_number(a, "a")
    b = _validate_number(b, "b")
    return a * b


def divide(a: object, b: object) -> Number:
    """Return the quotient *a* / *b*.

    Raises
    ------
    DivisionByZeroError
        If *b* is zero.
    """
    a = _validate_number(a, "a")
    b = _validate_number(b, "b")
    if b == 0:
        raise DivisionByZeroError("Division by zero is undefined.")
    return a / b
