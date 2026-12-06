# SampleTest2

## Calculator Package

A lightweight Python calculator library providing basic arithmetic operations and a command‑line interface.

### Installation

```bash
pip install .  # if packaged, otherwise ensure the `calculator` directory is on PYTHONPATH
```

### Usage (Programmatic)

```python
from calculator import add, subtract, multiply, divide

print(add(2, 3))          # 5
print(subtract(5, 2))     # 3
print(multiply(4, 2.5))   # 10.0
print(divide(7, 2))       # 3.5
```

### Usage (CLI)

```bash
python -m calculator add 1 2
# => 3
python -m calculator sub 5 3
# => 2
python -m calculator mul 4 2
# => 8
python -m calculator div 7 2
# => 3.5
```

Use `--help` for more information:

```bash
python -m calculator --help
```

Use `--version` to see the package version:

```bash
python -m calculator --version
```

Project initialized with TORQ CODE.
