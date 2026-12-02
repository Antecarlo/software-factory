"""Shared helpers for the factory scripts. Standard library only."""

from __future__ import annotations

import copy
import json
import re
import subprocess
from pathlib import Path

FRAMEWORK_VERSION = "0.1.0"
CONFIG_NAME = "factory.json"

DEFAULT_CONFIG: dict = {
    "framework_version": FRAMEWORK_VERSION,
    "method": "sdd+tdd",
    "review": False,
    "stack": [],
    "base_branch": "main",
    "task_branch_regex": r"^task/(?P<id>.+)$",
    # Any change to these paths needs a human. Entries ending in "/" are
    # directory prefixes, other entries are globs.
    "protected_paths": [
        "docs/vision.md",
        "docs/architecture.md",
        "docs/decisions/",
        "docs/tasks/*/spec.md",
        "docs/tasks/*/plan.md",
        "factory.json",
        ".factory/",
        ".github/",
    ],
    # Adding files is fine, but changing or deleting existing ones needs a human.
    "append_only_paths": ["tests/", "e2e/", "**/*.test.*", "**/*.spec.*"],
    "required_layers": ["static", "tests", "traceability"],
    "timeout_seconds": 900,
    "commands": {"static": [], "tests": [], "ui": [], "runtime": []},
    "runtime_logs": [],
    "runtime_error_patterns": ["Traceback \\(most recent call last\\)", "Uncaught "],
    "traceability": {
        "criteria_regex": r"^\s*[-*]\s*(?:\[[ xX]\]\s*)?(?P<id>AC-\d+)\b[:.\-]?\s*(?P<text>.*)$",
        "id_regex": r"\bAC-\d+\b",
        "test_globs": [
            "tests/**",
            "test/**",
            "e2e/**",
            "**/*.test.*",
            "**/*.spec.*",
        ],
        "exempt_globs": ["docs/**", "**/*.md"],
    },
    "risk": {
        "ignore_globs": ["docs/**", "tests/**", "**/*.md", ".factory/**", ".github/**"],
        "schema_globs": ["**/migrations/**", "**/*.sql", "prisma/**"],
        "api_globs": ["**/openapi.*", "**/*.proto"],
        "deploy_globs": [
            "**/Dockerfile*",
            "docker-compose*.yml",
            "**/*.tf",
            "infra/**",
            "deploy/**",
        ],
    },
    "independent_review": {"cmd": "", "timeout_seconds": 1800},
    "workspace": {
        "port_base": 3000,
        "port_block": 10,
        "max_slots": 100,
        "ports": {"web": 0, "api": 1},
        "database_url": "sqlite:///./.factory/data/{db}.sqlite3",
        "setup_commands": [],
    },
    "hooks": {"pre_push_layers": ["static"]},
}


def deep_merge(base: dict, override: dict) -> dict:
    """Merge override into a copy of base. Lists and scalars are replaced."""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def load_config(root: Path) -> dict:
    path = Path(root) / CONFIG_NAME
    if not path.exists():
        raise FileNotFoundError(
            f"{CONFIG_NAME} not found in {root}. Run the installer first."
        )
    try:
        user = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{CONFIG_NAME} is not valid JSON: {exc}") from exc
    return deep_merge(DEFAULT_CONFIG, user)


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a glob with ** support into a regex. '*' never crosses '/'."""
    i, n, out = 0, len(pattern), []
    while i < n:
        c = pattern[i]
        if c == "*":
            if pattern[i : i + 3] == "**/":
                out.append("(?:.*/)?")
                i += 3
                continue
            if pattern[i : i + 2] == "**":
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(c))
        i += 1
    return re.compile("^" + "".join(out) + "$")


def matches_glob(path: str, patterns: list[str]) -> bool:
    return any(glob_to_regex(p).match(path) for p in patterns)


def matches_entry(path: str, entries: list[str]) -> bool:
    """Match a path against protected-path entries (prefixes ending in / or globs)."""
    for entry in entries:
        if entry.endswith("/"):
            if path.startswith(entry):
                return True
        elif glob_to_regex(entry).match(path) or path.startswith(entry + "/"):
            return True
    return False


def run(
    cmd,
    cwd=None,
    env=None,
    timeout=None,
    shell=False,
) -> subprocess.CompletedProcess:
    """Run a command and capture combined output. Never raises on exit code."""
    try:
        return subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            shell=shell,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout if isinstance(exc.stdout, str) else ""
        return subprocess.CompletedProcess(
            cmd, 124, output + f"\n[timed out after {timeout}s]\n"
        )
    except FileNotFoundError as exc:
        return subprocess.CompletedProcess(cmd, 127, f"{exc}\n")


def git(root, *args, check=True) -> str:
    result = run(["git", *args], cwd=root)
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stdout.strip()}")
    return result.stdout.strip()


def sanitize(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return cleaned or "workspace"
