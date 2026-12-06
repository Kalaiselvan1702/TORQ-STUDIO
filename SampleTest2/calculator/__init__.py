"""Calculator package exposing basic arithmetic operations.

Provides:
- add(a, b)
- subtract(a, b)
- multiply(a, b)
- divide(a, b)
"""

from .core import add, subtract, multiply, divide, CalculatorError, DivisionByZeroError

__all__ = [
    "add",
    "subtract",
    "multiply",
    "divide",
    "CalculatorError",
    "DivisionByZeroError",
]
