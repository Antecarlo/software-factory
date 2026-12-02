#!/usr/bin/env python3
"""Install the software factory framework into a project.

Run it from the framework repo and point it at a project:

    python3 install.py /path/to/project

It asks for the method, the review setting and the stack. Existing files are
never overwritten, except the framework-owned files in .factory/.
"""

from __future__ import annotations

import argparse
import json
import stat
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "core"))

from factory_lib import (
    CONFIG_NAME,
    DEFAULT_CONFIG,
    FRAMEWORK_VERSION,
    git,
    run,
)

METHODS = ["sdd+tdd", "sdd", "tdd", "bdd", "contract-first", "spike-then-spec"]
START = "<!-- software-factory:start -->"
END = "<!-- software-factory:end -->"
CODEOWNERS_START = "# software-factory:start"
CODEOWNERS_END = "# software-factory:end"
GITIGNORE_LINES = [
    ".factory/reports/",
    ".factory/workspace.json",
    ".factory/data/",
    "__pycache__/",
    ".env",
]


class Actions:
    def __init__(self):
        self.lines: list[str] = []

    def add(self, verb: str, path) -> None:
        self.lines.append(f"  {verb:<10} {path}")


def discover_stacks() -> dict[str, dict]:
    stacks = {}
    for file in sorted((HERE / "stacks").glob("*/stack.json")):
        stacks[file.parent.name] = json.loads(file.read_text(encoding="utf-8"))
    return stacks


def ask(prompt: str, default: str, choices: list[str] | None = None) -> str:
    suffix = f" [{'/'.join(choices)}]" if choices else ""
    while True:
        answer = input(f"{prompt}{suffix} (default: {default}): ").strip() or default
        if not choices or answer in choices:
            return answer
        print(f"  choose one of: {', '.join(choices)}")


def write_file(
    path: Path, text: str, actions: Actions, root: Path, mode: int | None = None
) -> None:
    existed = path.exists()
    if existed and path.read_text(encoding="utf-8") == text:
        actions.add("unchanged", path.relative_to(root))
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        actions.add("updated" if existed else "created", path.relative_to(root))
    if mode is not None:
        path.chmod(path.stat().st_mode | mode)


def ensure_block(
    path: Path,
    block: str,
    start: str,
    end: str,
    replace: bool,
    actions: Actions,
    root: Path,
) -> None:
    wrapped = f"{start}\n{block.strip()}\n{end}\n"
    rel = path.relative_to(root)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(wrapped, encoding="utf-8")
        actions.add("created", rel)
        return
    text = path.read_text(encoding="utf-8")
    if start in text and end in text:
        if not replace:
            actions.add("kept", rel)
            return
        head, rest = text.split(start, 1)
        tail = rest.split(end, 1)[1].lstrip("\n")
        path.write_text(head + wrapped + tail, encoding="utf-8")
        actions.add("updated", rel)
        return
    separator = "" if text.endswith("\n\n") or not text else "\n"
    path.write_text(text + separator + wrapped, encoding="utf-8")
    actions.add("appended", rel)


def install_core(root: Path, actions: Actions) -> None:
    factory = root / ".factory"
    for name in (
        "factory_lib.py",
        "verify.py",
        "workspace_setup.py",
        "verifier_prompt.md",
    ):
        mode = stat.S_IXUSR if name.endswith(".py") else None
        write_file(
            factory / name,
            (HERE / "core" / name).read_text(encoding="utf-8"),
            actions,
            root,
            mode,
        )
    hook = HERE / "core" / "hooks" / "pre-push"
    write_file(
        factory / "hooks" / "pre-push",
        hook.read_text(encoding="utf-8"),
        actions,
        root,
        stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH,
    )
    write_file(factory / "VERSION", FRAMEWORK_VERSION + "\n", actions, root)


def install_instructions(root: Path, replace: bool, actions: Actions) -> None:
    for name in ("AGENTS.md", "CLAUDE.md"):
        block = (HERE / "templates" / name).read_text(encoding="utf-8")
        ensure_block(root / name, block, START, END, replace, actions, root)


def install_docs(root: Path, actions: Actions) -> None:
    source = HERE / "templates" / "docs"
    for file in sorted(source.rglob("*")):
        if not file.is_file():
            continue
        target = root / "docs" / file.relative_to(source)
        if target.exists():
            actions.add("kept", target.relative_to(root))
            continue
        write_file(target, file.read_text(encoding="utf-8"), actions, root)
    lessons = root / "docs" / "lessons.md"
    if lessons.exists():
        actions.add("kept", lessons.relative_to(root))
    else:
        write_file(
            lessons, (HERE / "lessons.md").read_text(encoding="utf-8"), actions, root
        )


def default_base_branch(root: Path) -> str:
    for candidate in ("main", "master"):
        probe = run(["git", "rev-parse", "--verify", "--quiet", candidate], cwd=root)
        if probe.returncode == 0:
            return candidate
    return "main"


def build_config(
    root: Path, method: str, review: bool, stacks: dict[str, dict], chosen: list[str]
) -> dict:
    commands: dict[str, list] = {"static": [], "tests": [], "ui": [], "runtime": []}
    setup: list[str] = []
    for name in chosen:
        stack = stacks[name]
        for layer, entries in stack.get("commands", {}).items():
            commands[layer].extend(entries)
        setup.extend(stack.get("setup_commands", []))
    workspace = dict(DEFAULT_CONFIG["workspace"])
    workspace["setup_commands"] = setup
    return {
        "framework_version": FRAMEWORK_VERSION,
        "method": method,
        "review": review,
        "stack": chosen,
        "base_branch": default_base_branch(root),
        "protected_paths": DEFAULT_CONFIG["protected_paths"],
        "append_only_paths": DEFAULT_CONFIG["append_only_paths"],
        "required_layers": DEFAULT_CONFIG["required_layers"],
        "commands": commands,
        "runtime_logs": [],
        "independent_review": DEFAULT_CONFIG["independent_review"],
        "workspace": workspace,
        "hooks": DEFAULT_CONFIG["hooks"],
    }


def install_config(root: Path, config: dict, actions: Actions) -> None:
    path = root / CONFIG_NAME
    if path.exists():
        actions.add("kept", path.relative_to(root))
        return
    write_file(path, json.dumps(config, indent=2) + "\n", actions, root)


def codeowners_block(config: dict, owner: str) -> str:
    lines = ["# Protected paths: changes need approval from the code owner."]
    lines.append(
        "# Turn on 'Require review from Code Owners' in the branch protection rules."
    )
    for entry in config["protected_paths"]:
        lines.append(f"/{entry} {owner}")
    return "\n".join(lines)


def install_ci(
    root: Path, config: dict, stacks: dict[str, dict], owner: str, actions: Actions
) -> None:
    steps = []
    for name in config["stack"]:
        steps.extend(stacks[name].get("ci_steps", []))
    template = (HERE / "templates" / "github" / "workflows" / "verify.yml").read_text(
        encoding="utf-8"
    )
    text = template.replace(
        "{{SETUP_STEPS}}\n", "\n".join(steps) + "\n" if steps else ""
    )
    target = root / ".github" / "workflows" / "verify.yml"
    if target.exists():
        actions.add("kept", target.relative_to(root))
    else:
        write_file(target, text, actions, root)
    ensure_block(
        root / ".github" / "CODEOWNERS",
        codeowners_block(config, owner),
        CODEOWNERS_START,
        CODEOWNERS_END,
        False,
        actions,
        root,
    )


def install_gitignore(
    root: Path, chosen: list[str], stacks: dict[str, dict], actions: Actions
) -> None:
    wanted = list(GITIGNORE_LINES)
    for name in chosen:
        wanted.extend(stacks[name].get("gitignore", []))
    path = root / ".gitignore"
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    present = {line.strip() for line in existing.splitlines()}
    missing = [line for line in wanted if line not in present]
    if not missing:
        actions.add("unchanged", ".gitignore")
        return
    prefix = "" if not existing or existing.endswith("\n") else "\n"
    path.write_text(existing + prefix + "\n".join(missing) + "\n", encoding="utf-8")
    actions.add("updated" if existing else "created", ".gitignore")


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Install the software factory into a project."
    )
    parser.add_argument(
        "target", nargs="?", default=".", help="project directory (a git repo)"
    )
    parser.add_argument("--method", choices=METHODS)
    parser.add_argument(
        "--review", choices=["on", "off"], help="human review before merge"
    )
    parser.add_argument("--stack", help="comma-separated stacks, e.g. python,react")
    parser.add_argument(
        "--owner", help="GitHub owner of protected paths, e.g. @username"
    )
    parser.add_argument(
        "--hooks", action="store_true", help="set core.hooksPath to .factory/hooks"
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="refresh framework-owned files only (.factory/, AGENTS.md and CLAUDE.md blocks)",
    )
    parser.add_argument(
        "--force", action="store_true", help="replace the managed blocks too"
    )
    parser.add_argument("--yes", action="store_true", help="never prompt, use defaults")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    target = Path(args.target).resolve()
    probe = run(
        ["git", "rev-parse", "--show-toplevel"], cwd=target if target.is_dir() else None
    )
    if probe.returncode != 0:
        print(
            f"error: {target} is not inside a git repository. Run 'git init' first.",
            file=sys.stderr,
        )
        return 2
    root = Path(probe.stdout.strip())

    stacks = discover_stacks()
    interactive = sys.stdin.isatty() and not args.yes and not args.update
    method = args.method or (
        ask("Method", "sdd+tdd", METHODS) if interactive else "sdd+tdd"
    )
    review_arg = args.review or (
        ask("Human review before merge", "off", ["on", "off"]) if interactive else "off"
    )
    if args.stack is not None:
        chosen = [s for s in args.stack.split(",") if s]
    elif interactive:
        raw = ask("Stacks (comma-separated)", "python,react")
        chosen = [s.strip() for s in raw.split(",") if s.strip()]
    else:
        chosen = []
    unknown = [s for s in chosen if s not in stacks]
    if unknown:
        print(
            f"error: unknown stack(s): {', '.join(unknown)}. Available: {', '.join(stacks)}",
            file=sys.stderr,
        )
        return 2
    owner = args.owner or "@OWNER"

    actions = Actions()
    install_core(root, actions)
    install_instructions(root, args.update or args.force, actions)
    if not args.update:
        config = build_config(root, method, review_arg == "on", stacks, chosen)
        install_config(root, config, actions)
        if (root / CONFIG_NAME).exists():
            config = json.loads((root / CONFIG_NAME).read_text(encoding="utf-8"))
        install_docs(root, actions)
        install_ci(root, config, stacks, owner, actions)
        install_gitignore(root, chosen, stacks, actions)
    if args.hooks:
        git(root, "config", "core.hooksPath", ".factory/hooks")
        actions.add("configured", "core.hooksPath = .factory/hooks")

    print(f"Software factory {FRAMEWORK_VERSION} installed in {root}\n")
    print("\n".join(actions.lines))
    print("\nNext steps:")
    print("  1. Fill in docs/vision.md and docs/architecture.md.")
    print(f"  2. Review {CONFIG_NAME}: check the commands (set 'cwd' for monorepos).")
    if owner == "@OWNER":
        print(
            "  3. Replace @OWNER in .github/CODEOWNERS and turn on 'Require review from Code Owners'."
        )
    if not args.hooks:
        print("  4. Enable the git hook: git config core.hooksPath .factory/hooks")
    print(
        "  5. Orca: set the worktree setup script to: python3 .factory/workspace_setup.py"
    )
    print("  6. Commit the result on a branch and open a pull request.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
