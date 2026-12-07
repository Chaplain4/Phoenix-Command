"""BUG-22: Save Session must reject bad paths instead of crashing the app."""

import pytest

from phoenix_command.session.game_state import GameState
from phoenix_command.session.persistence import save_game_state, session_path_error


def test_empty_path_rejected() -> None:
    assert session_path_error("") is not None
    assert session_path_error("   ") is not None


def test_missing_folder_rejected(tmp_path) -> None:
    target = tmp_path / "no_such_dir" / "session.json"
    error = session_path_error(str(target))
    assert error is not None
    assert "does not exist" in error


def test_directory_path_rejected(tmp_path) -> None:
    error = session_path_error(str(tmp_path))
    assert error is not None
    assert "folder" in error.lower()


def test_valid_path_accepted(tmp_path) -> None:
    assert session_path_error(str(tmp_path / "session.json")) is None


def test_save_to_invalid_path_raises_oserror(tmp_path) -> None:
    """Caller (MainWindow._save_session) catches OSError; the write must raise it, not abort."""
    with pytest.raises(OSError):
        save_game_state(str(tmp_path), GameState())


def test_overlong_filename_is_reported_not_raised(tmp_path) -> None:
    """BUG-2026-11-19-01: Path.is_dir() raises ENAMETOOLONG for ~300-char names."""
    target = tmp_path / ("a" * 300 + ".json")
    error = session_path_error(str(target))
    assert error is not None
    assert "too long" in error.lower()


def test_nul_filename_rejected(tmp_path) -> None:
    error = session_path_error(str(tmp_path / "x\x00.json"))
    assert error is not None
    assert "NUL" in error
