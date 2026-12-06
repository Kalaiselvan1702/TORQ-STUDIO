"""Calculator package.

Exposes the arithmetic helpers from :mod:`calculator.operations` at the
package level so users can write either::

    from calculator.operations import add, subtract, multiply, divide
    from calculator import add, subtract, multiply, divide
"""

from calculator.operations import add, subtract, multiply, divide

__all__ = ['add', 'subtract', 'multiply', 'divide']