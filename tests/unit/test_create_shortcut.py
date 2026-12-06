"""Unit tests for idempotent non-destructive cross-platform desktop shortcut helper."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from create_shortcut import create_shortcuts  # noqa: E402


def test_linux_shortcut_idempotent_non_destructive_and_executable(tmp_path: Path) -> None:
    app_dir = tmp_path / "applications"
    desk_dir = tmp_path / "Desktop"
    icon_dir = tmp_path / "icons"

    check0 = create_shortcuts(
        repo_root=REPO_ROOT,
        exec_path="/usr/bin/tim-personal-assistant",
        include_desktop=True,
        check_only=True,
        app_dir=app_dir,
        desktop_dir=desk_dir,
        icon_base_dir=icon_dir,
        platform_name="linux",
    )
    assert check0["needs_confirmation"] is False
    assert check0["existing"] == []

    first = create_shortcuts(
        repo_root=REPO_ROOT,
        exec_path="/usr/bin/tim-personal-assistant",
        include_desktop=True,
        force=False,
        app_dir=app_dir,
        desktop_dir=desk_dir,
        icon_base_dir=icon_dir,
        platform_name="linux",
    )
    assert first["created"] is True
    assert first["needs_confirmation"] is False
    desktop_entry = app_dir / "tim-assistant.desktop"
    assert desktop_entry.is_file()
    assert (desk_dir / "tim-assistant.desktop").is_file()
    content = desktop_entry.read_text(encoding="utf-8")
    assert "Name=Tim Personal Assistant" in content
    assert "/usr/bin/tim-personal-assistant" in content
    if os.name == "posix":
        assert stat.S_IMODE(desktop_entry.stat().st_mode) == 0o755

    # Re-run without --force must refuse to overwrite
    second = create_shortcuts(
        repo_root=REPO_ROOT,
        exec_path="/usr/bin/tim-personal-assistant",
        include_desktop=True,
        force=False,
        app_dir=app_dir,
        desktop_dir=desk_dir,
        icon_base_dir=icon_dir,
        platform_name="linux",
    )
    assert second["created"] is False
    assert second["needs_confirmation"] is True
    assert len(second["existing"]) == 2

    # With force=True overwrites cleanly
    forced = create_shortcuts(
        repo_root=REPO_ROOT,
        exec_path="/usr/bin/tim-personal-assistant",
        include_desktop=True,
        force=True,
        app_dir=app_dir,
        desktop_dir=desk_dir,
        icon_base_dir=icon_dir,
        platform_name="linux",
    )
    assert forced["created"] is True
    assert forced["needs_confirmation"] is False
