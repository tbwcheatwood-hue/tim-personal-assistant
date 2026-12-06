"""Idempotent cross-platform desktop shortcut helper (Linux XDG .desktop & Windows .lnk)."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess  # nosec B404
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _quote_desktop_arg(val: str) -> str:
    escaped = val.replace("\\", "\\\\").replace('"', '\\"')
    if any(ch.isspace() or ch == '"' for ch in val):
        return f'"{escaped}"'
    return escaped


def render_linux_desktop_entry(
    *, exec_path: str, repo_root: Path, icon_value: str
) -> str:
    """Render an XDG Desktop Entry for Tim Personal Assistant."""
    exec_line = (
        f"env BRIDGE_REPO_ROOT={_quote_desktop_arg(str(repo_root))} "
        f"{_quote_desktop_arg(exec_path)}"
    )
    return (
        "[Desktop Entry]\n"
        "Version=1.0\n"
        "Type=Application\n"
        "Name=Tim Personal Assistant\n"
        "GenericName=Local AI Personal Assistant\n"
        "Comment=Native desktop personal assistant powered by tim-mcp-bridge\n"
        f"Exec={exec_line}\n"
        f"Path={repo_root}\n"
        f"Icon={icon_value}\n"
        "Terminal=false\n"
        "Categories=Utility;Office;Development;\n"
        "Keywords=assistant;gemini;lmstudio;mcp;homelab;voice;\n"
        "StartupNotify=true\n"
    )


def _install_linux_icon(icon_base_dir: Path, repo_root: Path) -> str:
    svg_src = repo_root / "docs" / "images" / "tim-mcp-bridge.svg"
    if svg_src.is_file():
        dest_dir = icon_base_dir / "hicolor" / "scalable" / "apps"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / "tim-assistant.svg"
        shutil.copy2(svg_src, dest)
        return str(dest)
    png_src = repo_root / "desktop" / "src-tauri" / "icons" / "128x128.png"
    if png_src.is_file():
        dest_dir = icon_base_dir / "hicolor" / "128x128" / "apps"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / "tim-assistant.png"
        shutil.copy2(png_src, dest)
        return str(dest)
    return "tim-assistant"


def _default_exec_path(repo_root: Path) -> str:
    installed = shutil.which("tim-personal-assistant")
    if installed:
        return installed
    release_bin = (
        repo_root
        / "desktop"
        / "src-tauri"
        / "target"
        / "release"
        / ("tim-personal-assistant.exe" if os.name == "nt" else "tim-personal-assistant")
    )
    if release_bin.is_file():
        return str(release_bin)
    return "tim-personal-assistant"


def create_shortcuts(
    *,
    repo_root: Path = REPO_ROOT,
    exec_path: str | None = None,
    include_desktop: bool = False,
    force: bool = False,
    check_only: bool = False,
    app_dir: Path | None = None,
    desktop_dir: Path | None = None,
    icon_base_dir: Path | None = None,
    platform_name: str | None = None,
) -> dict[str, object]:
    """Create Linux .desktop or Windows .lnk shortcuts non-destructively unless force=True."""
    target_os = platform_name or ("windows" if os.name == "nt" else "linux")
    resolved_exec = exec_path or _default_exec_path(repo_root)

    if target_os == "windows":
        base_appdata = Path(os.environ.get("APPDATA", str(Path.home() / "AppData/Roaming")))
        resolved_app = app_dir or (base_appdata / "Microsoft/Windows/Start Menu/Programs")
        resolved_desk = desktop_dir or (Path.home() / "Desktop")
        fname = "Tim Personal Assistant.lnk"
    else:
        xdg_data = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local/share")))
        resolved_app = app_dir or (xdg_data / "applications")
        resolved_desk = desktop_dir or (Path.home() / "Desktop")
        resolved_icon_base = icon_base_dir or (xdg_data / "icons")
        fname = "tim-assistant.desktop"

    targets = [resolved_app / fname]
    if include_desktop:
        targets.append(resolved_desk / fname)

    existing = [str(p) for p in targets if p.exists()]
    if check_only:
        return {
            "platform": target_os,
            "targets": [str(p) for p in targets],
            "existing": existing,
            "created": False,
            "needs_confirmation": bool(existing),
        }

    if existing and not force:
        return {
            "platform": target_os,
            "targets": [str(p) for p in targets],
            "existing": existing,
            "written": [],
            "created": False,
            "needs_confirmation": True,
        }

    if target_os == "windows":
        ps_bin = shutil.which("powershell.exe") or "powershell.exe"
        icon_ico = repo_root / "desktop" / "src-tauri" / "icons" / "icon.ico"
        icon_loc = str(icon_ico) if icon_ico.is_file() else resolved_exec
        written: list[str] = []
        for target in targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            env = {
                **os.environ,
                "TIM_SC_LINK": str(target),
                "TIM_SC_TARGET": resolved_exec,
                "TIM_SC_WORKDIR": str(repo_root),
                "TIM_SC_ICON": icon_loc,
            }
            script = (
                "$ws = New-Object -ComObject WScript.Shell; "
                "$s = $ws.CreateShortcut($env:TIM_SC_LINK); "
                "$s.TargetPath = $env:TIM_SC_TARGET; "
                "$s.WorkingDirectory = $env:TIM_SC_WORKDIR; "
                "$s.IconLocation = $env:TIM_SC_ICON; "
                "$s.Description = 'Tim Personal Assistant'; "
                "$s.Save()"
            )
            # Fixed non-interactive powershell invocation with env-bound parameters.
            subprocess.run(  # nosec B603
                [ps_bin, "-NoProfile", "-NonInteractive", "-Command", script],
                env=env,
                check=True,
                shell=False,
            )
            written.append(str(target))
        return {
            "platform": target_os,
            "targets": [str(p) for p in targets],
            "existing": [],
            "written": written,
            "created": True,
            "needs_confirmation": False,
        }

    icon_val = _install_linux_icon(resolved_icon_base, repo_root)
    desktop_text = render_linux_desktop_entry(
        exec_path=resolved_exec,
        repo_root=repo_root,
        icon_value=icon_val,
    )
    written = []
    for target in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(desktop_text, encoding="utf-8")
        # XDG desktop launchers require user executable bit (0755).
        os.chmod(target, 0o755)  # noqa: S103  # nosec B103
        written.append(str(target))

    return {
        "platform": target_os,
        "targets": [str(p) for p in targets],
        "existing": [],
        "written": written,
        "created": True,
        "needs_confirmation": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create Tim Personal Assistant shortcut")
    parser.add_argument("--desktop", action="store_true", help="Also create Desktop shortcut")
    parser.add_argument("--force", action="store_true", help="Overwrite existing shortcuts")
    parser.add_argument("--check", action="store_true", help="Check existing shortcuts only")
    parser.add_argument("--exec-path", default=None, help="Explicit executable/AppImage path")
    parser.add_argument("--app-dir", type=Path, default=None)
    parser.add_argument("--desktop-dir", type=Path, default=None)
    args = parser.parse_args(argv)

    result = create_shortcuts(
        exec_path=args.exec_path,
        include_desktop=args.desktop,
        force=args.force,
        check_only=args.check,
        app_dir=args.app_dir,
        desktop_dir=args.desktop_dir,
    )
    import json

    sys.stdout.write(json.dumps(result, indent=2) + "\n")
    if result.get("needs_confirmation") and not args.check:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
