from __future__ import annotations

import json
import sys
from pathlib import Path

from conftest import commit_all, layer_status, run_verify, set_commands, sh


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def add_spec(root: Path, task: str = "t1", criteria=("AC-1", "AC-2")) -> None:
    body = "\n".join(f"- {c}: behavior {c}" for c in criteria)
    write(
        root,
        f"docs/tasks/{task}/spec.md",
        f"# spec\n\n## Acceptance criteria\n\n{body}\n",
    )


# --- basics -----------------------------------------------------------------


def test_docs_only_change_passes(project):
    write(project, "docs/features.md", "# Features\n\n- login\n")
    commit_all(project)
    code, report, out = run_verify(project)
    assert code == 0, out
    assert report["result"] == "passed"
    assert layer_status(report)["static"] == "passed"
    assert layer_status(report)["traceability"] == "passed"
    assert layer_status(report)["ui"] == "skipped"


def test_report_records_commit_and_task(project):
    write(project, "docs/features.md", "x\n")
    commit_all(project)
    _, report, _ = run_verify(project)
    assert report["commit"] == sh(project, "git", "rev-parse", "HEAD").strip()
    assert report["task"] == "t1"
    assert report["dirty"] is False


def test_failing_command_fails_and_stops(project):
    set_commands(project, static=[{"name": "boom", "cmd": "echo broken; exit 3"}])
    write(project, "docs/features.md", "x\n")
    commit_all(project)
    code, report, out = run_verify(project)
    assert code == 1
    status = layer_status(report)
    assert status["static"] == "failed"
    assert status["tests"] == "not_run"
    assert "broken" in out


def test_keep_going_runs_later_layers(project):
    set_commands(project, static=[{"name": "boom", "cmd": "exit 1"}])
    write(project, "docs/features.md", "x\n")
    commit_all(project)
    code, report, _ = run_verify(project, "--keep-going")
    assert code == 1
    assert layer_status(report)["tests"] == "passed"


def test_required_layer_skipped_fails(project):
    set_commands(project, static=[])
    write(project, "docs/features.md", "x\n")
    commit_all(project)
    code, report, _ = run_verify(project)
    assert code == 1
    assert layer_status(report)["static"] == "failed"


def test_missing_config_is_a_usage_error(project):
    (project / "factory.json").unlink()
    code, _, out = run_verify(project)
    assert code == 2
    assert "factory.json" in out


def test_unknown_layer_is_a_usage_error(project):
    code, _, _ = run_verify(project, "--layers", "nope")
    assert code == 2


# --- traceability -----------------------------------------------------------


def test_traceability_fails_when_a_criterion_has_no_test(project):
    add_spec(project)
    write(project, "src/app.py", "x = 1\n")
    write(project, "tests/test_app.py", "# AC-1\ndef test_a():\n    pass\n")
    commit_all(project)
    code, report, out = run_verify(project)
    assert code == 1
    assert layer_status(report)["traceability"] == "failed"
    assert "AC-2" in out


def test_traceability_passes_when_all_criteria_are_referenced(project):
    add_spec(project)
    write(project, "src/app.py", "x = 1\n")
    write(
        project,
        "tests/test_app.py",
        "def test_ac_1_ok():  # AC-1\n    pass\n\ndef test_ac_2_ok():  # AC-2\n    pass\n",
    )
    commit_all(project)
    code, report, out = run_verify(project)
    assert code == 0, out
    trace = next(item for item in report["layers"] if item["name"] == "traceability")
    assert trace["mapping"]["AC-1"] == ["tests/test_app.py"]


def test_ac_1_does_not_match_ac_10(project):
    add_spec(project, criteria=("AC-1",))
    write(project, "src/app.py", "x = 1\n")
    write(project, "tests/test_app.py", "# covers AC-10 only\n")
    commit_all(project)
    code, _, _ = run_verify(project)
    assert code == 1


def test_no_task_fails_for_code_changes(project):
    sh(project, "git", "checkout", "-q", "-b", "feature/x")
    write(project, "src/app.py", "x = 1\n")
    commit_all(project)
    code, report, out = run_verify(project)
    assert code == 1
    assert layer_status(report)["traceability"] == "failed"
    assert "no task detected" in out


def test_task_can_come_from_the_command_line(project):
    sh(project, "git", "checkout", "-q", "-b", "feature/x")
    add_spec(project, task="t9", criteria=("AC-1",))
    write(project, "src/app.py", "x = 1\n")
    write(project, "tests/test_app.py", "# AC-1\n")
    commit_all(project)
    code, report, _ = run_verify(project, "--task", "t9")
    assert code == 0
    assert report["task"] == "t9"


# --- protected paths --------------------------------------------------------


def test_protected_path_change_requires_human_approval(project):
    write(project, "docs/vision.md", "# New vision\n")
    commit_all(project)
    code, report, out = run_verify(project)
    assert code == 0
    assert report["requires_human_approval"] is True
    assert [e["path"] for e in report["protected_touched"]] == ["docs/vision.md"]
    assert "human approval required" in out


def test_unprotected_change_needs_no_approval(project):
    write(project, "docs/features.md", "x\n")
    commit_all(project)
    _, report, _ = run_verify(project)
    assert report["requires_human_approval"] is False


def test_weakening_the_checks_is_flagged(project):
    config = json.loads((project / "factory.json").read_text(encoding="utf-8"))
    config["required_layers"] = []
    write(project, "factory.json", json.dumps(config))
    write(project, ".factory/extra.txt", "# changed\n")
    commit_all(project)
    _, report, _ = run_verify(project, "--layers", "static")
    paths = {e["path"] for e in report["protected_touched"]}
    assert {"factory.json", ".factory/extra.txt"} <= paths


def _commit_on_main(project: Path, rel: str, text: str) -> None:
    sh(project, "git", "checkout", "-q", "main")
    write(project, rel, text)
    commit_all(project, "add on main")
    sh(project, "git", "checkout", "-q", "task/t1")


def test_adding_tests_is_fine_but_changing_existing_tests_is_flagged(project):
    _commit_on_main(project, "tests/test_old.py", "def test_old():\n    pass\n")
    sh(project, "git", "merge", "-q", "main")
    add_spec(project, criteria=("AC-1",))
    write(project, "tests/test_new.py", "# AC-1\n")
    write(project, "src/app.py", "x = 1\n")
    commit_all(project)
    _, report, _ = run_verify(project)
    flagged = {e["path"] for e in report["protected_touched"]}
    assert "tests/test_new.py" not in flagged
    assert "tests/test_old.py" not in flagged

    write(project, "tests/test_old.py", "def test_old():\n    assert True\n")
    commit_all(project)
    _, report, _ = run_verify(project)
    entry = next(
        e for e in report["protected_touched"] if e["path"] == "tests/test_old.py"
    )
    assert entry["reason"] == "approved file changed or deleted"


def test_deleting_an_existing_test_is_flagged(project):
    _commit_on_main(project, "tests/test_old.py", "def test_old():\n    pass\n")
    sh(project, "git", "merge", "-q", "main")
    (project / "tests" / "test_old.py").unlink()
    commit_all(project)
    _, report, _ = run_verify(project)
    assert any(e["path"] == "tests/test_old.py" for e in report["protected_touched"])


# --- plan gate --------------------------------------------------------------


def test_plan_gate_blocks_multi_module_change_without_approved_plan(project):
    write(project, "backend/a.py", "x = 1\n")
    write(project, "frontend/b.js", "let x = 1\n")
    commit_all(project)
    code, report, out = run_verify(project, "--layers", "plan_gate")
    assert code == 1
    assert "more than one module" in out

    write(project, "docs/tasks/t1/plan.md", "---\nstatus: proposed\n---\n# plan\n")
    commit_all(project)
    code, _, out = run_verify(project, "--layers", "plan_gate")
    assert code == 1
    assert "not approved" in out

    write(project, "docs/tasks/t1/plan.md", "---\nstatus: approved\n---\n# plan\n")
    commit_all(project)
    code, report, _ = run_verify(project, "--layers", "plan_gate")
    assert code == 0
    assert layer_status(report)["plan_gate"] == "passed"


def test_plan_gate_ignores_single_module_changes(project):
    write(project, "backend/a.py", "x = 1\n")
    write(project, "backend/b.py", "y = 1\n")
    write(project, "pyproject.toml", "[project]\n")
    commit_all(project)
    code, _, _ = run_verify(project, "--layers", "plan_gate")
    assert code == 0


def test_plan_gate_flags_schema_and_deploy_changes(project):
    write(project, "backend/migrations/001.sql", "create table t(id int);\n")
    commit_all(project)
    code, _, out = run_verify(project, "--layers", "plan_gate")
    assert code == 1
    assert "schema or migration change" in out


def test_plan_can_force_approval_with_requires_approval(project):
    write(
        project,
        "docs/tasks/t1/plan.md",
        "---\nstatus: proposed\nrequires_approval: true\n---\n",
    )
    write(project, "backend/a.py", "x = 1\n")
    commit_all(project)
    code, _, _ = run_verify(project, "--layers", "plan_gate")
    assert code == 1


# --- runtime logs -----------------------------------------------------------


def test_runtime_layer_fails_on_errors_in_logs(project):
    set_commands(
        project,
        runtime=[
            {
                "name": "start",
                "cmd": "mkdir -p logs && echo 'Traceback (most recent call last):' > logs/app.log",
            }
        ],
    )
    config = json.loads((project / "factory.json").read_text(encoding="utf-8"))
    config["runtime_logs"] = ["logs/*.log"]
    write(project, "factory.json", json.dumps(config))
    commit_all(project)
    code, _, out = run_verify(project, "--layers", "runtime")
    assert code == 1
    assert "logs/app.log:1" in out


def test_runtime_layer_passes_with_clean_logs(project):
    set_commands(
        project,
        runtime=[
            {"name": "start", "cmd": "mkdir -p logs && echo 'all good' > logs/app.log"}
        ],
    )
    config = json.loads((project / "factory.json").read_text(encoding="utf-8"))
    config["runtime_logs"] = ["logs/*.log"]
    write(project, "factory.json", json.dumps(config))
    commit_all(project)
    code, _, _ = run_verify(project, "--layers", "runtime")
    assert code == 0


def test_runtime_layer_fails_when_no_log_file_exists(project):
    config = json.loads((project / "factory.json").read_text(encoding="utf-8"))
    config["runtime_logs"] = ["logs/*.log"]
    write(project, "factory.json", json.dumps(config))
    commit_all(project)
    code, _, out = run_verify(project, "--layers", "runtime")
    assert code == 1
    assert "no log files matched" in out


# --- independent review -----------------------------------------------------


def set_verifier(project: Path, cmd: str) -> None:
    config = json.loads((project / "factory.json").read_text(encoding="utf-8"))
    config["independent_review"]["cmd"] = cmd
    write(project, "factory.json", json.dumps(config))


PASS_CMD = 'printf \'{"verdict": "pass", "findings": []}\' > "$FACTORY_VERIFIER_OUTPUT"'


def test_independent_review_passes(project):
    set_verifier(project, PASS_CMD)
    commit_all(project)
    code, report, out = run_verify(project, "--layers", "independent_review")
    assert code == 0, out
    assert layer_status(report)["independent_review"] == "passed"


def test_independent_review_fail_verdict_fails(project):
    set_verifier(
        project,
        'printf \'{"verdict": "fail", "findings": ["AC-2 not met"]}\' > "$FACTORY_VERIFIER_OUTPUT"',
    )
    commit_all(project)
    code, _, out = run_verify(project, "--layers", "independent_review")
    assert code == 1
    assert "AC-2 not met" in out


def test_independent_review_requires_a_verdict(project):
    set_verifier(project, "true")
    commit_all(project)
    code, _, out = run_verify(project, "--layers", "independent_review")
    assert code == 1
    assert "no verdict" in out


def test_independent_review_refuses_a_dirty_tree(project):
    set_verifier(project, PASS_CMD)
    commit_all(project)
    write(project, "docs/features.md", "uncommitted\n")
    code, _, out = run_verify(project, "--layers", "independent_review")
    assert code == 1
    assert "uncommitted" in out


def test_verifier_gets_the_diff_and_the_criteria_but_not_the_author_log(project):
    add_spec(project, criteria=("AC-1",))
    write(project, "docs/tasks/t1/log.md", "AUTHOR REASONING: I think this is fine\n")
    write(project, "src/app.py", "VALUE = 42\n")
    check = (
        "test ! -e docs/tasks/t1/log.md && "
        "grep -q 'VALUE = 42' \"$FACTORY_VERIFIER_INPUT\" && "
        "grep -q 'AC-1' \"$FACTORY_VERIFIER_INPUT\" && "
        "! grep -q 'AUTHOR REASON'\"\"'ING' \"$FACTORY_VERIFIER_INPUT\" && " + PASS_CMD
    )
    set_verifier(project, check)
    commit_all(project)
    code, _, out = run_verify(project, "--layers", "independent_review")
    assert code == 0, out


def test_verifier_worktree_is_removed_afterwards(project):
    set_verifier(project, PASS_CMD)
    commit_all(project)
    run_verify(project, "--layers", "independent_review")
    listing = sh(project, "git", "worktree", "list", "--porcelain")
    assert "factory-verifier" not in listing


def test_pre_push_hook_blocks_the_base_branch(project):
    hook = project / ".factory" / "hooks" / "pre-push"
    blocked = __import__("subprocess").run(
        [sys.executable, str(hook)],
        cwd=project,
        input="refs/heads/x abc refs/heads/main def\n",
        capture_output=True,
        text=True,
        check=False,
    )
    assert blocked.returncode == 1
    assert "blocked" in blocked.stdout

    allowed = __import__("subprocess").run(
        [sys.executable, str(hook)],
        cwd=project,
        input="refs/heads/x abc refs/heads/task/t1 def\n",
        capture_output=True,
        text=True,
        check=False,
        env={**__import__("os").environ, "FACTORY_SKIP_HOOK_VERIFY": "1"},
    )
    assert allowed.returncode == 0
