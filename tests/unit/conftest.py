"""
Shared pytest fixtures and helpers for unit tests.

Unit tests import ``src`` directly (repo root is on sys.path when
pytest runs from the repository root).  This module provides common
token-level assertions used across lexer / parser test modules.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def token_kinds(tokens):
    """Return just the TokenKind names of a token stream."""
    return [t.kind.name for t in tokens]


def token_values(tokens):
    """Return just the string values of a token stream."""
    return [t.value for t in tokens]


@pytest.fixture
def src_path():
    """Absolute path to the src/ directory."""
    return Path(__file__).resolve().parents[2] / "src"
