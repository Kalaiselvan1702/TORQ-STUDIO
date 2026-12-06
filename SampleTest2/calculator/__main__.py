"""Entry point for running the calculator package as a module.

Allows execution via:
    python -m calculator <operation> <a> <b>
"""

from .cli import main

if __name__ == "__main__":
    main()
