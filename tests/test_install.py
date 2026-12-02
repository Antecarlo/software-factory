from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from conftest import REPO, commit_all, sh


def install(target: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(REPO / "install.py"), str(target), "--yes", *args],
        capture_output=True,
        text=True,
        check=False,
    )


def fresh_repo(tmp_path: Path) -> Path:
    root = tmp_path / "app"
    root.mkdir()
    sh(root, "git", "init", "-q", "-b", "main")
    sh(root, "git", "config", "user.email", "t@example.com")
    sh(root, "git", "config", "user.name", "Test")
    return root


def snapshot(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and ".git/" not in str(p) and "__pycache__" not in str(p)
    }


def test_not_a_git_repo_is_an_error(tmp_path):
    result = install(tmp_path)
    assert result.returncode == 2
    assert "git" in result.stderr


def test_installs_the_expected_files(tmp_path):
    root = fresh_repo(tmp_path)
    result = install(root, "--owner", "@me")
    assert result.returncode == 0, result.stderr
    for rel in [
        ".factory/verify.py",
        ".factory/workspace_setup.py",
        ".factory/factory_lib.py",
        ".factory/hooks/pre-push",
        "AGENTS.md",
        "CLAUDE.md",
        "factory.json",
        "docs/vision.md",
        "docs/architecture.md",
        "docs/features.md",
        "docs/lessons.md",
        "docs/decisions/0000-template.md",
        "docs/tasks/_template/spec.md",
        ".github/workflows/verify.yml",
        ".github/CODEOWNERS",
        ".gitignore",
    ]:
        assert (root / rel).exists(), rel
    assert "@AGENTS.md" in (root / "CLAUDE.md").read_text(encoding="utf-8")


def test_second_run_changes_nothing(tmp_path):
    root = fresh_repo(tmp_path)
    install(root, "--owner", "@me")
    before = snapshot(root)
    assert install(root, "--owner", "@me").returncode == 0
    assert snapshot(root) == before


def test_existing_agents_md_is_kept_and_a_block_is_appended(tmp_path):
    root = fresh_repo(tmp_path)
    (root / "AGENTS.md").write_text("# My rules\n\nBe nice.\n", encoding="utf-8")
    install(root)
    text = (root / "AGENTS.md").read_text(encoding="utf-8")
    assert text.startswith("# My rules")
    assert "software-factory:start" in text
    install(root)
    assert (root / "AGENTS.md").read_text(encoding="utf-8").count(
        "software-factory:start"
    ) == 1


def test_docs_written_by_the_user_are_never_overwritten(tmp_path):
    root = fresh_repo(tmp_path)
    install(root)
    (root / "docs" / "vision.md").write_text("MY VISION\n", encoding="utf-8")
    (root / "docs" / "lessons.md").write_text("MY LESSONS\n", encoding="utf-8")
    install(root)
    install(root, "--update")
    assert (root / "docs" / "vision.md").read_text(encoding="utf-8") == "MY VISION\n"
    assert (root / "docs" / "lessons.md").read_text(encoding="utf-8") == "MY LESSONS\n"


def test_existing_config_is_kept(tmp_path):
    root = fresh_repo(tmp_path)
    install(root)
    config = json.loads((root / "factory.json").read_text(encoding="utf-8"))
    config["base_branch"] = "develop"
    (root / "factory.json").write_text(json.dumps(config), encoding="utf-8")
    install(root, "--method", "tdd")
    after = json.loads((root / "factory.json").read_text(encoding="utf-8"))
    assert after["base_branch"] == "develop"


def test_update_refreshes_core_only(tmp_path):
    root = fresh_repo(tmp_path)
    install(root)
    (root / ".factory" / "verify.py").write_text("# stale\n", encoding="utf-8")
    config_before = (root / "factory.json").read_bytes()
    result = install(root, "--update")
    assert result.returncode == 0
    assert (root / ".factory" / "verify.py").read_text(encoding="utf-8") != "# stale\n"
    assert (root / "factory.json").read_bytes() == config_before


def test_codeowners_lists_protected_paths_with_the_owner(tmp_path):
    root = fresh_repo(tmp_path)
    install(root, "--owner", "@alice")
    text = (root / ".github" / "CODEOWNERS").read_text(encoding="utf-8")
    assert "docs/vision.md @alice" in text
    assert "/factory.json @alice" in text or "factory.json @alice" in text
    assert "@OWNER" not in text


def test_default_owner_placeholder_is_reported(tmp_path):
    root = fresh_repo(tmp_path)
    result = install(root)
    assert "@OWNER" in result.stdout


def test_unknown_stack_is_a_usage_error(tmp_path):
    root = fresh_repo(tmp_path)
    result = install(root, "--stack", "cobol")
    assert result.returncode == 2
    assert "cobol" in result.stderr
    assert not (root / "factory.json").exists()


def test_python_and_react_commands_are_merged(tmp_path):
    root = fresh_repo(tmp_path)
    assert install(root, "--stack", "python,react").returncode == 0
    config = json.loads((root / "factory.json").read_text(encoding="utf-8"))
    names = " ".join(step["name"] for step in config["commands"]["static"])
    assert "ruff" in names.lower()
    assert "tsc" in names.lower() or "typecheck" in names.lower()
    assert config["stack"] == ["python", "react"]
    workflow = (root / ".github" / "workflows" / "verify.yml").read_text(
        encoding="utf-8"
    )
    assert "{{SETUP_STEPS}}" not in workflow
    assert "setup-python" in workflow and "setup-node" in workflow


def test_method_and_review_are_written_to_the_config(tmp_path):
    root = fresh_repo(tmp_path)
    install(root, "--method", "bdd", "--review", "on")
    config = json.loads((root / "factory.json").read_text(encoding="utf-8"))
    assert config["method"] == "bdd"
    assert config["review"] is True


def test_review_is_off_by_default(tmp_path):
    root = fresh_repo(tmp_path)
    install(root)
    config = json.loads((root / "factory.json").read_text(encoding="utf-8"))
    assert config["review"] is False


def test_hooks_flag_sets_hooks_path(tmp_path):
    root = fresh_repo(tmp_path)
    install(root, "--hooks")
    assert sh(root, "git", "config", "core.hooksPath").strip() == ".factory/hooks"


def test_installed_repo_passes_verify_on_a_docs_change(tmp_path):
    """End to end: install with the python stack's real commands skipped, then verify."""
    root = fresh_repo(tmp_path)
    (root / "README.md").write_text("# app\n", encoding="utf-8")
    commit_all(root, "init")
    install(root, "--owner", "@me")
    config = json.loads((root / "factory.json").read_text(encoding="utf-8"))
    config["commands"] = {
        "static": [{"name": "ok", "cmd": "true"}],
        "tests": [{"name": "ok", "cmd": "true"}],
        "ui": [],
        "runtime": [],
    }
    (root / "factory.json").write_text(json.dumps(config), encoding="utf-8")
    commit_all(root, "install")
    sh(root, "git", "checkout", "-q", "-b", "task/x")
    (root / "docs" / "features.md").write_text("- thing\n", encoding="utf-8")
    commit_all(root, "doc")
    result = subprocess.run(
        [sys.executable, str(root / ".factory" / "verify.py")],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
