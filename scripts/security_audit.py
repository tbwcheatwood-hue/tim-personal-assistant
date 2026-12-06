"""Read-only Stage 9 security, hygiene, and version-parity audit script."""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

from bridge.version import get_version

REPO_ROOT = Path(__file__).resolve().parents[1]
LITERAL_SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"(?i)\bBearer[ \t]+[A-Za-z0-9._~+/=-]{12,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)


def main() -> int:
    """Run read-only static checks across repository files and print JSON report."""
    findings: list[dict[str, str]] = []

    tracked_out = subprocess.check_output(
        ["git", "-C", str(REPO_ROOT), "ls-files"],
        text=True,
    )
    tracked_files = [line.strip() for line in tracked_out.splitlines() if line.strip()]

    # 1. Version parity check across Python & desktop manifests
    version_file = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    pkg_version = str(pyproject["project"]["version"])
    runtime_version = get_version()
    all_versions = {
        "VERSION": version_file,
        "pyproject.toml": pkg_version,
        "runtime": runtime_version,
    }
    if (REPO_ROOT / "desktop").is_dir():
        desktop_pkg = json.loads(
            (REPO_ROOT / "desktop" / "package.json").read_text(encoding="utf-8")
        )
        cargo_toml = tomllib.loads(
            (REPO_ROOT / "desktop" / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8")
        )
        tauri_conf_data = json.loads(
            (REPO_ROOT / "desktop" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8")
        )
        all_versions.update(
            {
                "desktop/package.json": str(desktop_pkg.get("version", "")),
                "desktop/src-tauri/Cargo.toml": str(cargo_toml["package"]["version"]),
                "desktop/src-tauri/tauri.conf.json": str(tauri_conf_data.get("version", "")),
            }
        )
    if len(set(all_versions.values())) != 1:
        findings.append(
            {
                "id": "AUD-001",
                "severity": "high",
                "file": "VERSION",
                "detail": f"Version mismatch across manifests: {all_versions}",
            }
        )

    # 2. Gemini CLI project config check
    gemini_cfg_path = REPO_ROOT / ".gemini" / "settings.json"
    if gemini_cfg_path.is_file():
        gemini_cfg = json.loads(gemini_cfg_path.read_text(encoding="utf-8"))
        tim_lab = gemini_cfg.get("mcpServers", {}).get("tim-lab", {})
        if tim_lab.get("trust") is not False:
            findings.append(
                {
                    "id": "AUD-002",
                    "severity": "high",
                    "file": ".gemini/settings.json",
                    "detail": "tim-lab trust must be false",
                }
            )
        if not tim_lab.get("includeTools"):
            findings.append(
                {
                    "id": "AUD-003",
                    "severity": "medium",
                    "file": ".gemini/settings.json",
                    "detail": "includeTools allowlist missing",
                }
            )

    # 3. AST & pattern checks on src/bridge/*.py
    for py_path in sorted((REPO_ROOT / "src" / "bridge").rglob("*.py")):
        rel = str(py_path.relative_to(REPO_ROOT))
        src = py_path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id in {"print", "eval", "exec"}:
                    findings.append(
                        {
                            "id": "AUD-SRC-CALL",
                            "severity": "high",
                            "file": f"{rel}:{node.lineno}",
                            "detail": f"Prohibited call {node.func.id}()",
                        }
                    )
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "sys"
                and node.attr == "stdout"
                and rel != "src/bridge/memory_admin.py"
            ):
                findings.append(
                    {
                        "id": "AUD-STDOUT",
                        "severity": "high",
                        "file": f"{rel}:{node.lineno}",
                        "detail": "sys.stdout reference outside CLI tool",
                    }
                )
        if re.search(r"follow_redirects\s*=\s*True", src):
            findings.append(
                {
                    "id": "AUD-REDIRECT",
                    "severity": "high",
                    "file": rel,
                    "detail": "follow_redirects=True found",
                }
            )
        if "shell=True" in src:
            findings.append(
                {
                    "id": "AUD-SHELL",
                    "severity": "critical",
                    "file": rel,
                    "detail": "shell=True found",
                }
            )

    # 4. Secret scan across all tracked files (excluding test redaction fixtures)
    for rel in tracked_files:
        if rel.startswith("tests/") or rel == "src/bridge/policy_patterns.py":
            continue
        p = REPO_ROOT / rel
        if p.is_file():
            content = p.read_text(encoding="utf-8", errors="ignore")
            if any(pat.search(content) for pat in LITERAL_SECRET_PATTERNS):
                findings.append(
                    {
                        "id": "AUD-SECRET",
                        "severity": "critical",
                        "file": rel,
                        "detail": "Potential secret-like pattern detected in tracked file",
                    }
                )

    # 5. Tauri desktop CSP & capability checks (if desktop/ exists)
    tauri_conf = REPO_ROOT / "desktop" / "src-tauri" / "tauri.conf.json"
    if tauri_conf.is_file():
        conf_data = json.loads(tauri_conf.read_text(encoding="utf-8"))
        app_cfg = conf_data.get("app", {})
        sec_cfg = app_cfg.get("security", {})
        csp = str(sec_cfg.get("csp", ""))
        if app_cfg.get("withGlobalTauri") is True:
            findings.append(
                {
                    "id": "AUD-TAURI-GLOBAL",
                    "severity": "high",
                    "file": "desktop/src-tauri/tauri.conf.json",
                    "detail": "Tauri withGlobalTauri must remain false",
                }
            )
        if sec_cfg.get("dangerousDisableAssetCspModification") is True:
            findings.append(
                {
                    "id": "AUD-TAURI-CSP-BYPASS",
                    "severity": "high",
                    "file": "desktop/src-tauri/tauri.conf.json",
                    "detail": "dangerousDisableAssetCspModification must remain false",
                }
            )
        if "connect-src 'none'" not in csp or "object-src 'none'" not in csp:
            findings.append(
                {
                    "id": "AUD-TAURI-CSP",
                    "severity": "high",
                    "file": "desktop/src-tauri/tauri.conf.json",
                    "detail": "Tauri CSP must restrict connect-src 'none' and object-src 'none'",
                }
            )
        if "'unsafe-eval'" in csp or "'unsafe-inline'" in csp:
            findings.append(
                {
                    "id": "AUD-TAURI-CSP-UNSAFE",
                    "severity": "high",
                    "file": "desktop/src-tauri/tauri.conf.json",
                    "detail": "Tauri CSP must not allow unsafe-inline or unsafe-eval",
                }
            )

    tauri_caps = REPO_ROOT / "desktop" / "src-tauri" / "capabilities" / "default.json"
    if tauri_caps.is_file():
        caps_data = json.loads(tauri_caps.read_text(encoding="utf-8"))
        perms = [str(p) for p in caps_data.get("permissions", [])]
        forbidden_prefixes = ("shell:", "fs:", "http:", "process:")
        bad_perms = [p for p in perms if p.startswith(forbidden_prefixes)]
        if bad_perms:
            findings.append(
                {
                    "id": "AUD-TAURI-CAPS",
                    "severity": "high",
                    "file": "desktop/src-tauri/capabilities/default.json",
                    "detail": f"Prohibited frontend Tauri capabilities: {bad_perms}",
                }
            )

    unavailable_tools = [
        tool for tool in ("bandit", "pip-audit") if shutil.which(tool) is None
    ]

    report = {
        "tracked_file_count": len(tracked_files),
        "tracked_files": tracked_files,
        "versions": {
            "VERSION": version_file,
            "pyproject": pkg_version,
            "runtime": runtime_version,
        },
        "unavailable_external_tools": unavailable_tools,
        "findings_count": len(findings),
        "findings": findings,
    }
    sys.stdout.write(json.dumps(report, indent=2) + "\n")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
