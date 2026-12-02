from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from conftest import commit_all, sh


def setup(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(root / ".factory" / "workspace_setup.py"), *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )


def read_env(root: Path) -> dict[str, str]:
    values = {}
    for line in (root / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.startswith("#"):
            key, _, value = line.partition("=")
            values[key] = value
    return values


def make_worktree(project: Path, branch: str) -> Path:
    path = project.parent / f"wt-{branch.replace('/', '-')}"
    sh(project, "git", "worktree", "add", "-q", "-b", branch, str(path), "main")
    return path


def test_two_worktrees_get_different_ports_and_databases(project):
    sh(project, "git", "checkout", "-q", "main")
    one = make_worktree(project, "task/one")
    two = make_worktree(project, "task/two")
    assert setup(one).returncode == 0
    assert setup(two).returncode == 0
    env1, env2 = read_env(one), read_env(two)
    assert env1["WEB_PORT"] != env2["WEB_PORT"]
    assert env1["API_PORT"] != env2["API_PORT"]
    assert env1["DATABASE_URL"] != env2["DATABASE_URL"]
    assert env1["FACTORY_WORKSPACE"] == "task-one"


def test_rerun_keeps_the_same_slot_and_a_single_block(project):
    sh(project, "git", "checkout", "-q", "main")
    wt = make_worktree(project, "task/one")
    setup(wt)
    first = read_env(wt)
    setup(wt)
    assert read_env(wt) == first
    text = (wt / ".env").read_text(encoding="utf-8")
    assert text.count(">>> factory workspace") == 1


def test_ports_follow_the_contract(project):
    sh(project, "git", "checkout", "-q", "main")
    wt = make_worktree(project, "task/one")
    setup(wt)
    info = json.loads((wt / ".factory" / "workspace.json").read_text(encoding="utf-8"))
    base = 3000 + info["slot"] * 10
    assert info["ports"] == {"web": base, "api": base + 1}


def test_env_is_copied_from_the_main_checkout(project):
    sh(project, "git", "checkout", "-q", "main")
    (project / ".env").write_text("SECRET=abc\n", encoding="utf-8")
    wt = make_worktree(project, "task/one")
    setup(wt)
    env = read_env(wt)
    assert env["SECRET"] == "abc"
    assert "WEB_PORT" in env


def test_existing_env_content_is_preserved(project):
    sh(project, "git", "checkout", "-q", "main")
    wt = make_worktree(project, "task/one")
    (wt / ".env").write_text("KEEP=me\n", encoding="utf-8")
    setup(wt)
    setup(wt)
    env = read_env(wt)
    assert env["KEEP"] == "me"


def test_task_creates_docs_from_the_template(project):
    sh(project, "git", "checkout", "-q", "main")
    wt = make_worktree(project, "task/one")
    result = setup(wt, "--task", "one")
    assert result.returncode == 0, result.stderr
    task_dir = wt / "docs" / "tasks" / "one"
    assert {p.name for p in task_dir.iterdir()} == {"spec.md", "plan.md", "log.md"}
    assert "{{task}}" not in (task_dir / "spec.md").read_text(encoding="utf-8")


def test_release_frees_the_slot_for_reuse(project):
    sh(project, "git", "checkout", "-q", "main")
    one = make_worktree(project, "task/one")
    two = make_worktree(project, "task/two")
    setup(one)
    port_one = read_env(one)["WEB_PORT"]
    assert setup(one, "--release").returncode == 0
    setup(two)
    assert read_env(two)["WEB_PORT"] == port_one


def test_setup_commands_run_and_failures_are_reported(project):
    sh(project, "git", "checkout", "-q", "main")
    config = json.loads((project / "factory.json").read_text(encoding="utf-8"))
    config["workspace"]["setup_commands"] = ["touch installed.flag"]
    (project / "factory.json").write_text(json.dumps(config), encoding="utf-8")
    commit_all(project, "setup commands")
    wt = make_worktree(project, "task/one")
    assert setup(wt).returncode == 0
    assert (wt / "installed.flag").exists()

    config["workspace"]["setup_commands"] = ["exit 7"]
    (wt / "factory.json").write_text(json.dumps(config), encoding="utf-8")
    result = setup(wt)
    assert result.returncode == 1
    assert "setup command failed" in result.stderr
    assert setup(wt, "--skip-install").returncode == 0
