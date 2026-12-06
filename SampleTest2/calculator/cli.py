"""Command‑line interface for the calculator package.

Usage:
    python -m calculator <operation> <a> <b>

Supported operations: add, sub, mul, div
"""

import argparse
import sys
from .core import add, subtract, multiply, divide, CalculatorError, DivisionByZeroError


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Simple calculator CLI")
    parser.add_argument("operation", choices=["add", "sub", "mul", "div"], help="Operation to perform")
    parser.add_argument("a", help="First operand (numeric)")
    parser.add_argument("b", help="Second operand (numeric)")
    parser.add_argument("--version", action="version", version="calculator 0.1.0")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    try:
        a = float(args.a) if "." in args.a else int(args.a)
        b = float(args.b) if "." in args.b else int(args.b)
    except ValueError:
        print("Error: operands must be numeric.", file=sys.stderr)
        sys.exit(1)
    try:
        if args.operation == "add":
            result = add(a, b)
        elif args.operation == "sub":
            result = subtract(a, b)
        elif args.operation == "mul":
            result = multiply(a, b)
        elif args.operation == "div":
            result = divide(a, b)
        else:
            raise RuntimeError("Unsupported operation")
        print(result)
    except DivisionByZeroError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    except CalculatorError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
