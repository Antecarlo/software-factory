"""Shared fixtures: a throwaway git project with the framework installed."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "core"))


def sh(cwd: Path, *cmd: str) -> str:
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    assert result.returncode == 0, f"{cmd} failed: {result.stdout}{result.stderr}"
    return result.stdout


def commit_all(cwd: Path, message: str = "change") -> None:
    sh(cwd, "git", "add", "-A")
    sh(cwd, "git", "commit", "-q", "-m", message)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A git repo on branch task/t1 with the framework installed and committed on main."""
    root = tmp_path / "proj"
    root.mkdir()
    sh(root, "git", "init", "-q", "-b", "main")
    sh(root, "git", "config", "user.email", "t@example.com")
    sh(root, "git", "config", "user.name", "Test")
    (root / "README.md").write_text("# proj\n", encoding="utf-8")
    commit_all(root, "init")
    sh(
        root,
        sys.executable,
        str(REPO / "install.py"),
        str(root),
        "--yes",
        "--owner",
        "@me",
    )
    # Use trivial commands so tests do not depend on ruff, pytest or node.
    config = json.loads((root / "factory.json").read_text(encoding="utf-8"))
    config["commands"] = {
        "static": [{"name": "static ok", "cmd": "true"}],
        "tests": [{"name": "tests ok", "cmd": "true"}],
        "ui": [],
        "runtime": [],
    }
    (root / "factory.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    commit_all(root, "install factory")
    sh(root, "git", "checkout", "-q", "-b", "task/t1")
    return root


def set_commands(root: Path, **layers) -> None:
    config = json.loads((root / "factory.json").read_text(encoding="utf-8"))
    config["commands"].update(layers)
    (root / "factory.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    commit_all(root, "config")


def run_verify(root: Path, *args: str) -> tuple[int, dict, str]:
    result = subprocess.run(
        [sys.executable, str(root / ".factory" / "verify.py"), *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    report_path = root / ".factory" / "reports" / "latest.json"
    report = (
        json.loads(report_path.read_text(encoding="utf-8"))
        if report_path.exists()
        else {}
    )
    return result.returncode, report, result.stdout + result.stderr


def layer_status(report: dict) -> dict[str, str]:
    return {item["name"]: item["status"] for item in report["layers"]}
