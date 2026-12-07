"""Unit tests for ColorGD's pure-Python core. Run without Blender:

    python -m pytest tests/unit -q
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TESTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, TESTS):
    if p not in sys.path:
        sys.path.insert(0, p)
