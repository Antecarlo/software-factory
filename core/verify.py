#!/usr/bin/env python3
"""Run the factory verification layers and write a report.

Layers, cheapest first: plan_gate, static, tests, traceability, ui, runtime,
independent_review. The run stops at the first failing layer unless
--keep-going is given. Results are written to .factory/reports/.

Exit codes: 0 passed, 1 failed, 2 usage or configuration error.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from factory_lib import (
    FRAMEWORK_VERSION,
    git,
    load_config,
    matches_entry,
    matches_glob,
    run,
)

LAYER_ORDER = [
    "plan_gate",
    "static",
    "tests",
    "traceability",
    "ui",
    "runtime",
    "independent_review",
]

METHOD_HINTS = {
    "sdd": "Check that every acceptance criterion is implemented by the changes "
    "and covered by a test.",
    "tdd": "Check that tests exist for the new behavior and that they assert "
    "behavior, not just execute code.",
    "sdd+tdd": "Check that every acceptance criterion is implemented by the "
    "changes, and that tests exist for it and assert behavior, not just "
    "execute code.",
    "bdd": "Check that every scenario is implemented by the changes and covered "
    "by an executable scenario.",
    "contract-first": "Check that the implementation matches the contract "
    "(types, schemas or API definitions) it was built against.",
    "spike-then-spec": "Check that the changes match the approved spec.",
}


class Context:
    def __init__(self, root: Path, cfg: dict, args: argparse.Namespace):
        self.root = root
        self.cfg = cfg
        self.args = args
        self.base_ref, self.merge_base = resolve_base(root, cfg, args.base)
        self.changes = changed_files(root, self.merge_base)
        self.task = detect_task(root, cfg, args.task)
        self.task_dir = root / "docs" / "tasks" / self.task if self.task else None
        self.timeout = cfg["timeout_seconds"]

    @property
    def paths(self) -> list[str]:
        return [p for _, p in self.changes]


def resolve_base(root: Path, cfg: dict, arg: str | None) -> tuple[str, str]:
    base = cfg["base_branch"]
    candidates = [arg] if arg else [f"origin/{base}", base]
    for ref in candidates:
        probe = run(
            ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], cwd=root
        )
        if probe.returncode == 0:
            return ref, git(root, "merge-base", "HEAD", ref)
    raise RuntimeError(
        f"Cannot find the base branch ({', '.join(candidates)}). "
        "Pass --base or fix base_branch in factory.json."
    )


def changed_files(root: Path, merge_base: str) -> list[tuple[str, str]]:
    changes: list[tuple[str, str]] = []
    out = git(
        root, "-c", "core.quotepath=false", "diff", "--name-status", "-M", merge_base
    )
    for line in out.splitlines():
        parts = line.split("\t")
        code = parts[0][:1]
        if code == "R":
            changes.append(("D", parts[1]))
            changes.append(("A", parts[2]))
        elif code == "C":
            changes.append(("A", parts[2]))
        elif code in ("A", "D"):
            changes.append((code, parts[1]))
        elif code in ("M", "T"):
            changes.append(("M", parts[1]))
    untracked = git(
        root, "-c", "core.quotepath=false", "ls-files", "--others", "--exclude-standard"
    )
    for path in untracked.splitlines():
        if path:
            changes.append(("A", path))
    return changes


def detect_task(root: Path, cfg: dict, arg: str | None) -> str | None:
    if arg:
        return arg
    if os.environ.get("FACTORY_TASK"):
        return os.environ["FACTORY_TASK"]
    branch = git(root, "rev-parse", "--abbrev-ref", "HEAD", check=False)
    if branch == "HEAD":
        branch = os.environ.get("GITHUB_HEAD_REF", "")
    match = re.match(cfg["task_branch_regex"], branch)
    return match.group("id") if match else None


def normalize(entry) -> dict:
    if isinstance(entry, str):
        return {"name": entry, "cmd": entry}
    entry = dict(entry)
    entry.setdefault("name", entry["cmd"])
    return entry


def run_steps(ctx: Context, entries: list) -> tuple[list[dict], bool]:
    steps, ok = [], True
    for raw in entries:
        entry = normalize(raw)
        cwd = ctx.root / entry.get("cwd", ".")
        env = {**os.environ, **entry.get("env", {})}
        started = time.time()
        result = run(entry["cmd"], cwd=cwd, env=env, timeout=ctx.timeout, shell=True)
        steps.append(
            {
                "name": entry["name"],
                "cmd": entry["cmd"],
                "cwd": entry.get("cwd", "."),
                "exit_code": result.returncode,
                "seconds": round(time.time() - started, 2),
                "output_tail": result.stdout[-4000:],
            }
        )
        if result.returncode != 0:
            ok = False
            break
    return steps, ok


def layer(name: str, status: str, notes=None, steps=None, **extra) -> dict:
    return {
        "name": name,
        "status": status,
        "notes": notes or [],
        "steps": steps or [],
        **extra,
    }


# --- layers -----------------------------------------------------------------


def risk_triggers(ctx: Context) -> list[str]:
    risk = ctx.cfg["risk"]
    paths = [p for p in ctx.paths if not matches_glob(p, risk["ignore_globs"])]
    triggers = []
    modules = {p.split("/")[0] for p in paths if "/" in p}
    if len(modules) > 1:
        triggers.append(f"more than one module changed: {', '.join(sorted(modules))}")
    for key, label in (
        ("schema_globs", "schema or migration change"),
        ("api_globs", "public API change"),
        ("deploy_globs", "deploy configuration change"),
    ):
        hits = [p for p in paths if matches_glob(p, risk[key])]
        if hits:
            triggers.append(f"{label}: {', '.join(hits[:3])}")
    return triggers


def layer_plan_gate(ctx: Context) -> dict:
    triggers = risk_triggers(ctx)
    plan = ctx.task_dir / "plan.md" if ctx.task_dir else None
    plan_text = plan.read_text(encoding="utf-8") if plan and plan.exists() else ""
    if re.search(
        r"^requires_approval:\s*true\s*$", plan_text, re.MULTILINE | re.IGNORECASE
    ):
        triggers.append("plan.md sets requires_approval: true")
    if not triggers:
        return layer("plan_gate", "passed", ["no risky change detected"], risk=[])
    if not ctx.task:
        return layer(
            "plan_gate",
            "failed",
            ["risky change but no task detected; name the branch task/<id>"] + triggers,
            risk=triggers,
        )
    if not plan_text:
        return layer(
            "plan_gate",
            "failed",
            [f"risky change needs an approved plan at docs/tasks/{ctx.task}/plan.md"]
            + triggers,
            risk=triggers,
        )
    if not re.search(
        r"^status:\s*approved\s*$", plan_text, re.MULTILINE | re.IGNORECASE
    ):
        return layer(
            "plan_gate",
            "failed",
            ["plan.md is not approved: a human must set 'status: approved'"] + triggers,
            risk=triggers,
        )
    return layer("plan_gate", "passed", ["plan approved"] + triggers, risk=triggers)


def layer_commands(ctx: Context, name: str) -> dict:
    entries = ctx.cfg["commands"].get(name, [])
    if not entries:
        return layer(name, "skipped", ["no commands configured"])
    steps, ok = run_steps(ctx, entries)
    return layer(name, "passed" if ok else "failed", steps=steps)


def parse_criteria(spec_text: str, regex: str) -> dict[str, str]:
    pattern = re.compile(regex)
    found: dict[str, str] = {}
    for line in spec_text.splitlines():
        match = pattern.match(line)
        if match:
            found[match.group("id")] = match.group("text").strip()
    return found


def project_files(root: Path) -> list[str]:
    out = git(
        root,
        "-c",
        "core.quotepath=false",
        "ls-files",
        "--cached",
        "--others",
        "--exclude-standard",
    )
    return [p for p in out.splitlines() if p]


def layer_traceability(ctx: Context) -> dict:
    tcfg = ctx.cfg["traceability"]
    if not ctx.changes:
        return layer("traceability", "passed", ["no changes against the base branch"])
    if all(matches_glob(p, tcfg["exempt_globs"]) for p in ctx.paths):
        return layer("traceability", "passed", ["all changes are exempt (docs only)"])
    if not ctx.task:
        return layer(
            "traceability",
            "failed",
            ["no task detected: name the branch task/<id> or pass --task"],
        )
    spec = ctx.task_dir / "spec.md"
    if not spec.exists():
        return layer(
            "traceability", "failed", [f"missing spec: docs/tasks/{ctx.task}/spec.md"]
        )
    criteria = parse_criteria(spec.read_text(encoding="utf-8"), tcfg["criteria_regex"])
    if not criteria:
        return layer(
            "traceability",
            "failed",
            ["spec.md has no acceptance criteria (AC-1, AC-2, ...)"],
        )
    id_re = re.compile(tcfg["id_regex"])
    mapping: dict[str, list[str]] = {cid: [] for cid in criteria}
    for path in project_files(ctx.root):
        if not matches_glob(path, tcfg["test_globs"]):
            continue
        file = ctx.root / path
        if not file.is_file() or file.stat().st_size > 1_000_000:
            continue
        try:
            text = file.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for cid in set(id_re.findall(text)) & set(criteria):
            mapping[cid].append(path)
    missing = [cid for cid, files in mapping.items() if not files]
    notes = [
        f"{cid}: {', '.join(files) or 'NO TEST'}" for cid, files in mapping.items()
    ]
    if missing:
        notes.insert(0, f"criteria without a test reference: {', '.join(missing)}")
    return layer(
        "traceability", "failed" if missing else "passed", notes, mapping=mapping
    )


def layer_runtime(ctx: Context) -> dict:
    entries = ctx.cfg["commands"].get("runtime", [])
    logs = ctx.cfg["runtime_logs"]
    if not entries and not logs:
        return layer("runtime", "skipped", ["no commands or log files configured"])
    steps, ok = run_steps(ctx, entries) if entries else ([], True)
    notes: list[str] = []
    if ok and logs:
        patterns = [re.compile(p) for p in ctx.cfg["runtime_error_patterns"]]
        files = sorted(
            {f for pattern in logs for f in ctx.root.glob(pattern) if f.is_file()}
        )
        if not files:
            ok = False
            notes.append(f"no log files matched: {', '.join(logs)}")
        for file in files:
            text = file.read_text(encoding="utf-8", errors="replace")
            for pattern in patterns:
                hit = pattern.search(text)
                if hit:
                    ok = False
                    line = text[: hit.start()].count("\n") + 1
                    notes.append(
                        f"{file.relative_to(ctx.root)}:{line} matches {pattern.pattern}"
                    )
    return layer("runtime", "passed" if ok else "failed", notes, steps)


def build_verifier_input(ctx: Context) -> str:
    prompt = (Path(__file__).resolve().parent / "verifier_prompt.md").read_text(
        encoding="utf-8"
    )
    method = ctx.cfg["method"]
    parts = [
        prompt.strip(),
        f"## Verification method\n\n{method}: {METHOD_HINTS.get(method, 'Check the changes against the plan.')}",
    ]
    for label, filename in (("Spec", "spec.md"), ("Approved plan", "plan.md")):
        file = ctx.task_dir / filename if ctx.task_dir else None
        if file and file.exists():
            parts.append(f"## {label}\n\n{file.read_text(encoding='utf-8').strip()}")
    diff = git(
        ctx.root,
        "diff",
        ctx.merge_base,
        "HEAD",
        "--",
        ".",
        ":(exclude,glob)docs/tasks/**/log.md",  # never show the author's notes
    )
    parts.append(f"## Changes\n\n```diff\n{diff}\n```")
    return "\n\n".join(parts) + "\n"


def layer_independent_review(ctx: Context) -> dict:
    cfg = ctx.cfg["independent_review"]
    if not cfg["cmd"].strip():
        return layer(
            "independent_review", "skipped", ["no verifier command configured"]
        )
    if git(ctx.root, "status", "--porcelain"):
        return layer(
            "independent_review",
            "failed",
            [
                (
                    "working tree has uncommitted changes; commit first so the "
                    "verifier reviews the same commit"
                )
            ],
        )
    tmp = Path(tempfile.mkdtemp(prefix="factory-verifier-"))
    worktree = tmp / "worktree"
    input_file, output_file = tmp / "verifier-input.md", tmp / "verdict.json"
    try:
        git(ctx.root, "worktree", "add", "--detach", str(worktree), "HEAD")
        for log in worktree.glob("docs/tasks/*/log.md"):
            log.unlink()  # the verifier must not see the author's notes
        input_file.write_text(build_verifier_input(ctx), encoding="utf-8")
        env = {
            **os.environ,
            "FACTORY_VERIFIER": "1",
            "FACTORY_VERIFIER_INPUT": str(input_file),
            "FACTORY_VERIFIER_OUTPUT": str(output_file),
        }
        started = time.time()
        result = run(
            cfg["cmd"],
            cwd=worktree,
            env=env,
            timeout=cfg["timeout_seconds"],
            shell=True,
        )
        step = {
            "name": "verifier",
            "cmd": cfg["cmd"],
            "cwd": "(fresh worktree)",
            "exit_code": result.returncode,
            "seconds": round(time.time() - started, 2),
            "output_tail": result.stdout[-4000:],
        }
        if result.returncode != 0:
            return layer(
                "independent_review", "failed", ["verifier command failed"], [step]
            )
        if not output_file.exists():
            return layer(
                "independent_review",
                "failed",
                ["verifier wrote no verdict file"],
                [step],
            )
        try:
            verdict = json.loads(output_file.read_text(encoding="utf-8"))
            outcome = verdict["verdict"]
        except (json.JSONDecodeError, KeyError, TypeError):
            return layer(
                "independent_review", "failed", ["verdict file is invalid"], [step]
            )
        findings = [str(f) for f in verdict.get("findings", [])]
        if outcome != "pass":
            return layer(
                "independent_review",
                "failed",
                ["verifier verdict: fail"] + findings,
                [step],
            )
        return layer("independent_review", "passed", findings, [step])
    finally:
        run(["git", "worktree", "remove", "--force", str(worktree)], cwd=ctx.root)
        shutil.rmtree(tmp, ignore_errors=True)


LAYER_FUNCS = {
    "plan_gate": layer_plan_gate,
    "static": lambda ctx: layer_commands(ctx, "static"),
    "tests": lambda ctx: layer_commands(ctx, "tests"),
    "traceability": layer_traceability,
    "ui": lambda ctx: layer_commands(ctx, "ui"),
    "runtime": layer_runtime,
    "independent_review": layer_independent_review,
}


# --- protected paths, report, output -----------------------------------------


def protected_touched(ctx: Context) -> list[dict]:
    touched = []
    for status, path in ctx.changes:
        if matches_entry(path, ctx.cfg["protected_paths"]):
            touched.append({"path": path, "status": status, "reason": "protected path"})
        elif status in ("M", "D") and matches_entry(path, ctx.cfg["append_only_paths"]):
            touched.append(
                {
                    "path": path,
                    "status": status,
                    "reason": "approved file changed or deleted",
                }
            )
    return touched


def write_report(ctx: Context, report: dict) -> Path:
    directory = ctx.root / ".factory" / "reports"
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = directory / f"verify-{report['commit'][:7]}-{stamp}.json"
    text = json.dumps(report, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")
    (directory / "latest.json").write_text(text, encoding="utf-8")
    return path


def print_summary(report: dict, report_path: Path) -> None:
    head = f"factory verify  commit {report['commit'][:7]}  branch {report['branch']}"
    if report["task"]:
        head += f"  task {report['task']}"
    print(head)
    marks = {"passed": "pass", "failed": "FAIL", "skipped": "skip", "not_run": " -- "}
    for item in report["layers"]:
        print(f"  [{marks[item['status']]}] {item['name']}")
        shown_steps = item["steps"] if item["status"] == "failed" else []
        for step in shown_steps:
            if step["exit_code"] != 0:
                tail = "\n".join(step["output_tail"].splitlines()[-12:])
                print(f"        {step['cmd']} -> exit {step['exit_code']}")
                for line in tail.splitlines():
                    print(f"          {line}")
        if item["status"] in ("failed", "skipped"):
            for note in item["notes"]:
                print(f"        {note}")
    print(f"result: {report['result'].upper()}")
    if report["requires_human_approval"]:
        print("human approval required: protected paths changed")
        for entry in report["protected_touched"]:
            print(f"  {entry['status']} {entry['path']} ({entry['reason']})")
    print(f"report: {report_path}")


def append_github_output(report: dict) -> None:
    target = os.environ.get("GITHUB_OUTPUT")
    if not target:
        return
    with open(target, "a", encoding="utf-8") as handle:
        handle.write(f"verify_passed={str(report['result'] == 'passed').lower()}\n")
        handle.write(
            f"requires_human_approval={str(report['requires_human_approval']).lower()}\n"
        )


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Run the factory verification layers.")
    parser.add_argument("--root", help="project root (default: parent of .factory)")
    parser.add_argument("--base", help="base ref to compare against")
    parser.add_argument("--task", help="task id (default: from the branch name)")
    parser.add_argument("--layers", help="comma-separated layers to run")
    parser.add_argument(
        "--keep-going", action="store_true", help="do not stop at the first failure"
    )
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    root = (
        Path(args.root).resolve()
        if args.root
        else Path(__file__).resolve().parent.parent
    )
    try:
        cfg = load_config(root)
        ctx = Context(root, cfg, args)
        selected = args.layers.split(",") if args.layers else LAYER_ORDER
        unknown = [name for name in selected if name not in LAYER_FUNCS]
        if unknown:
            raise ValueError(f"unknown layers: {', '.join(unknown)}")
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    results, stop = [], False
    for name in LAYER_ORDER:
        if name not in selected:
            continue
        if stop:
            results.append(layer(name, "not_run"))
            continue
        result = LAYER_FUNCS[name](ctx)
        if result["status"] == "skipped" and name in cfg["required_layers"]:
            result["status"] = "failed"
            result["notes"].append(f"required layer '{name}' was skipped")
        results.append(result)
        if result["status"] == "failed" and not args.keep_going:
            stop = True

    touched = protected_touched(ctx)
    failed = any(r["status"] == "failed" for r in results)
    report = {
        "schema": 1,
        "framework_version": FRAMEWORK_VERSION,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "commit": git(root, "rev-parse", "HEAD"),
        "branch": git(root, "rev-parse", "--abbrev-ref", "HEAD", check=False),
        "dirty": bool(git(root, "status", "--porcelain")),
        "base": ctx.base_ref,
        "merge_base": ctx.merge_base,
        "task": ctx.task,
        "method": cfg["method"],
        "review_required": cfg["review"],
        "changed_files": [{"status": s, "path": p} for s, p in ctx.changes],
        "layers": results,
        "protected_touched": touched,
        "requires_human_approval": bool(touched) or bool(cfg["review"]),
        "result": "failed" if failed else "passed",
    }
    path = write_report(ctx, report)
    print_summary(report, path)
    append_github_output(report)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
