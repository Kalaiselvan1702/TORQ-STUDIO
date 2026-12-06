import subprocess
import sys
import os
import pytest

# Helper to run the module as a script
def run_cli(args):
    cmd = [sys.executable, '-m', 'calculator', *args]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return result

@pytest.mark.parametrize(
    "op,a,b,expected_output",
    [
        ("add", "1", "2", "3"),
        ("sub", "5", "3", "2"),
        ("mul", "4", "2", "8"),
        ("div", "7", "2", "3.5"),
    ],
)
def test_cli_operations(op, a, b, expected_output):
    result = run_cli([op, a, b])
    assert result.returncode == 0
    assert result.stdout.strip() == expected_output

def test_cli_divide_by_zero():
    result = run_cli(["div", "1", "0"]) 
    assert result.returncode != 0
    assert "Error" in result.stderr

def test_cli_invalid_operand():
    result = run_cli(["add", "a", "1"]) 
    assert result.returncode != 0
    assert "Error" in result.stderr

def test_cli_help_and_version():
    # Help
    help_res = subprocess.run([sys.executable, '-m', 'calculator', '--help'], capture_output=True, text=True)
    assert help_res.returncode == 0
    assert "Simple calculator CLI" in help_res.stdout
    # Version
    version_res = subprocess.run([sys.executable, '-m', 'calculator', '--version'], capture_output=True, text=True)
    assert version_res.returncode == 0
    assert "calculator 0.1.0" in version_res.stdout
