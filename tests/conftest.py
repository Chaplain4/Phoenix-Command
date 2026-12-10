"""Root pytest fixtures."""

from __future__ import annotations

import os

# Must be set before any Qt import (geometry GUI tests are outside tests/gui/).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from phoenix_command.gui.widgets.edit_history import layer_edit_active


@pytest.fixture(autouse=True)
def _assert_layer_edit_guard_closed():
    """Paint/edit depth must not leak across tests."""
    yield
    assert layer_edit_active() is False
