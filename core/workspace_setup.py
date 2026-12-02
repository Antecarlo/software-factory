#!/usr/bin/env python3
"""The workspace contract: give a worktree its own ports, database and env file.

Run it inside a worktree, for example as the setup hook that runs when a
worktree is created. It is safe to run again: the same workspace keeps the
same ports and database.

Usage: workspace_setup.py [--name NAME] [--task ID] [--skip-install] [--release]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from factory_lib import git, load_config, run, sanitize

try:
    import fcntl
except ImportError:  # Windows: no locking, the registry is best effort
    fcntl = None

BLOCK_START = "# >>> factory workspace (managed, do not edit)"
BLOCK_END = "# <<< factory workspace"


def toplevel(start: Path) -> Path:
    return Path(git(start, "rev-parse", "--show-toplevel"))


def main_checkout(root: Path) -> Path:
    if os.environ.get("ORCA_ROOT_PATH"):
        return Path(os.environ["ORCA_ROOT_PATH"])
    out = git(root, "worktree", "list", "--porcelain")
    first = out.splitlines()[0]
    return Path(first.split(" ", 1)[1])


def registry_path(root: Path) -> Path:
    common = Path(git(root, "rev-parse", "--git-common-dir"))
    if not common.is_absolute():
        common = (root / common).resolve()
    return common / "factory-workspaces.json"


class Registry:
    """Slot registry shared by every worktree of the repository."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = None

    def __enter__(self):
        self.lock = open(str(self.path) + ".lock", "w")
        if fcntl:
            fcntl.flock(self.lock, fcntl.LOCK_EX)
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            self.data = {"slots": {}}
        return self

    def __exit__(self, *exc):
        self.path.write_text(json.dumps(self.data, indent=2) + "\n", encoding="utf-8")
        if fcntl:
            fcntl.flock(self.lock, fcntl.LOCK_UN)
        self.lock.close()

    def slot_for(self, name: str, max_slots: int) -> int:
        slots = self.data["slots"]
        if name in slots:
            return slots[name]
        used = set(slots.values())
        for candidate in range(max_slots):
            if candidate not in used:
                slots[name] = candidate
                return candidate
        raise RuntimeError(f"no free workspace slot (max_slots={max_slots})")

    def release(self, name: str) -> bool:
        return self.data["slots"].pop(name, None) is not None


def workspace_name(root: Path, arg: str | None) -> str:
    if arg:
        return sanitize(arg)
    if os.environ.get("FACTORY_WORKSPACE"):
        return sanitize(os.environ["FACTORY_WORKSPACE"])
    branch = git(root, "rev-parse", "--abbrev-ref", "HEAD", check=False)
    return sanitize(branch if branch and branch != "HEAD" else root.name)


def env_block(values: dict[str, str]) -> str:
    lines = [BLOCK_START] + [f"{k}={v}" for k, v in values.items()] + [BLOCK_END]
    return "\n".join(lines) + "\n"


def strip_block(text: str) -> str:
    start, end = text.find(BLOCK_START), text.find(BLOCK_END)
    if start == -1 or end == -1:
        return text
    return (text[:start] + text[end + len(BLOCK_END) :].lstrip("\n")).rstrip(
        "\n"
    ) + "\n"


def write_env(root: Path, source: Path | None, values: dict[str, str]) -> Path:
    target = root / ".env"
    if target.exists():
        base = target.read_text(encoding="utf-8")
    elif source and source.exists() and source.resolve() != target.resolve():
        base = source.read_text(encoding="utf-8")
    else:
        base = ""
    base = strip_block(base) if base else ""
    separator = "\n" if base and not base.endswith("\n\n") else ""
    target.write_text(base + separator + env_block(values), encoding="utf-8")
    return target


def create_task(root: Path, task: str) -> list[str]:
    template = root / "docs" / "tasks" / "_template"
    target = root / "docs" / "tasks" / task
    if not template.exists():
        return [
            f"no task template at {template.relative_to(root)}, task files not created"
        ]
    if target.exists():
        return [f"task docs/tasks/{task} already exists"]
    target.mkdir(parents=True)
    for file in sorted(template.iterdir()):
        if file.is_file():
            text = file.read_text(encoding="utf-8").replace("{{task}}", task)
            (target / file.name).write_text(text, encoding="utf-8")
    return [f"created docs/tasks/{task}/"]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Set up an isolated workspace.")
    parser.add_argument("--name", help="workspace name (default: branch name)")
    parser.add_argument("--task", help="create docs/tasks/<id>/ from the template")
    parser.add_argument(
        "--skip-install", action="store_true", help="do not run setup_commands"
    )
    parser.add_argument(
        "--release", action="store_true", help="free this workspace's slot"
    )
    parser.add_argument("--root", help="worktree path (default: current directory)")
    args = parser.parse_args(argv)

    try:
        root = toplevel(Path(args.root or os.getcwd()))
        cfg = load_config(root)
        name = workspace_name(root, args.name)
        ws = cfg["workspace"]
        with Registry(registry_path(root)) as registry:
            if args.release:
                freed = registry.release(name)
                print(f"released {name}" if freed else f"{name} had no slot")
                return 0
            slot = registry.slot_for(name, ws["max_slots"])
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    ports = {}
    for label, offset in ws["ports"].items():
        if offset >= ws["port_block"]:
            print(f"error: port offset for {label} exceeds port_block", file=sys.stderr)
            return 2
        ports[label] = ws["port_base"] + slot * ws["port_block"] + offset

    project = sanitize(Path(registry_path(root)).parent.parent.name).replace("-", "_")
    db_name = f"{project}_{name}".replace("-", "_")
    db_url = ws["database_url"].format(db=db_name)
    (root / ".factory" / "data").mkdir(parents=True, exist_ok=True)

    values = {
        "FACTORY_WORKSPACE": name,
        "DATABASE_NAME": db_name,
        "DATABASE_URL": db_url,
    }
    values.update({f"{label.upper()}_PORT": str(port) for label, port in ports.items()})
    env_file = write_env(root, main_checkout(root) / ".env", values)

    notes = create_task(root, args.task) if args.task else []

    if not args.skip_install:
        for command in ws["setup_commands"]:
            result = run(command, cwd=root, shell=True)
            if result.returncode != 0:
                print(
                    f"error: setup command failed: {command}\n{result.stdout}",
                    file=sys.stderr,
                )
                return 1
            notes.append(f"ran: {command}")

    summary = {
        "workspace": name,
        "slot": slot,
        "ports": ports,
        "database": db_url,
        "env_file": str(env_file.relative_to(root)),
        "task": args.task,
        "updated": datetime.now(timezone.utc).isoformat(),
    }
    (root / ".factory" / "workspace.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    print(f"workspace {name} (slot {slot})")
    for label, port in ports.items():
        print(f"  {label} port: {port}")
    print(f"  database: {db_url}")
    print(f"  env file: {summary['env_file']}")
    for note in notes:
        print(f"  {note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
