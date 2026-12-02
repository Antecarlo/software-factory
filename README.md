# Software factory

A small, stack-agnostic framework that takes a ticket through the code
lifecycle with AI agents, and keeps a script, not the agent, in charge of
saying whether the work is good.

You install it into your own repo. It adds a `docs/` folder for context, one
`verify` command, a workspace script for running agents in parallel, and CI
that enforces all of it.

It is built for solo work and for teams, one repo per project. Claude Code is
the main runtime. `AGENTS.md` is the entry file, so Codex, OpenCode, Pi and
others can use the same instructions.

## The lifecycle

| Step | What happens | What enforces it |
|---|---|---|
| 1. Context | Human-owned markdown in `docs/`. The agent proposes changes as diffs. | Protected paths need a human |
| 2. Plan | The agent writes `spec.md` and `plan.md` for the task, in the method you chose. | `plan_gate` layer: risky changes need an approved plan |
| 3. Build | One agent per worktree, each with its own ports, database and env file. | `workspace_setup.py` |
| 4. Verify | One command runs static checks, tests, spec traceability, UI, runtime and an optional fresh-agent review. | `verify.py` in git hooks and CI |
| 5. Merge | Automatic once verify passes. Human review is optional and off by default. | CI, branch protection, CODEOWNERS |
| 6. Deploy check | The build succeeded and the logs show a clean start. | Your CI or deploy step |
| 7. Learn | Agents add general lessons to `docs/lessons.md` at session close. | You promote them back into this repo |

### Principles

- **An agent never grades its own work.** Verification runs as a script in CI.
  The verify, lint and CI config are protected paths. Judgment checks go to a
  fresh agent that sees only the diff and what to check.
- **Context lives in markdown, not code.** You edit it in your editor. The agent
  may propose changes but cannot approve its own.
- **A correction received twice becomes a check.** A lint rule first, then a
  test, then a doc.
- **Plan approval depends on risk, not size.** More than one module, schema or
  public API changes, hard-to-undo changes, deploy config.

## Install

```bash
git clone <this repo> software-factory
cd /path/to/your/project          # must be a git repo
python3 /path/to/software-factory/install.py . --stack python,react --owner @your-github-user
```

Options:

| Flag | Meaning |
|---|---|
| `--method` | `sdd+tdd` (default), `sdd`, `tdd`, `bdd`, `contract-first`, `spike-then-spec` |
| `--review on\|off` | Human review before merge. Off by default. |
| `--stack` | Comma-separated: `python`, `react`. Empty means you fill in the commands. |
| `--owner` | GitHub owner for protected paths in `CODEOWNERS`. |
| `--hooks` | Set `core.hooksPath` to `.factory/hooks` (blocks pushes to main, runs verify). |
| `--update` | Refresh only framework-owned files (`.factory/` and the managed blocks). |
| `--force` | Also replace the managed blocks in `AGENTS.md` and `CLAUDE.md`. |
| `--yes` | Never prompt. |

The installer is safe to run again. It never overwrites your docs or your
`factory.json`. It appends a marked block to an existing `AGENTS.md`,
`CLAUDE.md` or `CODEOWNERS` instead of replacing them.

What it adds:

```
AGENTS.md, CLAUDE.md          entry files (CLAUDE.md points to AGENTS.md)
factory.json                  all configuration
.factory/                     verify.py, workspace_setup.py, hooks, verifier prompt
docs/                         vision, architecture, decisions, features, lessons, tasks/
.github/workflows/verify.yml  runs verify in CI
.github/CODEOWNERS            protected paths, owned by you
```

After installing: fill in `docs/vision.md` and `docs/architecture.md`, review
the commands in `factory.json`, replace the dependency-install placeholder in
the workflow, turn on "Require review from Code Owners" and make the
`verify` check required in branch protection.

## Method

You choose how a task is specified. The framework does not care which. The
agent proposes the spec or the tests that fit the method, and the verifier
checks against that method.

My default is SDD for the feature (`spec.md` with numbered acceptance criteria
`AC-1`, `AC-2`) plus TDD for the logic.

## Verify

```bash
python3 .factory/verify.py                 # all layers
python3 .factory/verify.py --layers static,tests
python3 .factory/verify.py --keep-going    # do not stop at the first failure
```

Exit code: 0 passed, 1 failed, 2 usage or config error. A JSON report is
written to `.factory/reports/` (`latest.json` is the newest).

Layers run from cheap to expensive and stop at the first failure:

| Layer | Checks |
|---|---|
| `plan_gate` | A risky change needs `docs/tasks/<id>/plan.md` with `status: approved`. |
| `static` | Your format, lint and type commands. |
| `tests` | Your unit test commands. |
| `traceability` | Every `AC-n` in `spec.md` is referenced by at least one test file. |
| `ui` | Your Playwright (or other) commands. |
| `runtime` | Start commands, then scan logs for error patterns. |
| `independent_review` | A fresh agent, in a new worktree at the same commit, gets only the diff, the spec, the plan and the method. It returns pass or fail. |

`required_layers` (default `static`, `tests`, `traceability`) must run and
pass. A required layer that is skipped counts as failed. Changes that only
touch docs are exempt from traceability.

The task id comes from `--task`, `FACTORY_TASK`, a branch named `task/<id>`,
or the PR branch in GitHub Actions.

### Independent review

Set `independent_review.cmd` in `factory.json` to a command that starts a
fresh agent. It receives these environment variables:

- `FACTORY_VERIFIER_INPUT`: a markdown file with instructions, method, spec,
  plan and the diff. The author's `log.md` is excluded.
- `FACTORY_VERIFIER_OUTPUT`: where to write `{"verdict": "pass|fail", "findings": []}`.

It runs in a temporary detached worktree, and the working tree must be clean
so the verifier sees the same commit that CI sees. Example with Claude Code:

```json
"independent_review": {
  "cmd": "claude -p \"$(cat $FACTORY_VERIFIER_INPUT)\" --permission-mode plan > /dev/null; test -f $FACTORY_VERIFIER_OUTPUT",
  "timeout_seconds": 1800
}
```

That example is only a shape. Check your runtime's flags and make sure the
verifier cannot edit files.

## Merge policy

- Review is off by default. If verify passes, nothing needs a human click.
- Changes that touch **protected paths** always need a human: the vision,
  architecture, ADRs, `spec.md`, `plan.md`, `factory.json`, `.factory/` and
  `.github/`. Verify flags them (`requires_human_approval` in the report and
  in the GitHub Actions output) and `CODEOWNERS` enforces them.
- **Append-only paths** (`tests/`, `e2e/`, `*.test.*`, `*.spec.*`) allow new
  files, but changing or deleting an existing test is flagged.
- Set `"review": true` in `factory.json` to require a human on every change.

## Parallel agents with Orca

Each worktree gets its own ports, database and env file:

```bash
python3 .factory/workspace_setup.py            # inside a worktree
python3 .factory/workspace_setup.py --task my-feature   # also creates docs/tasks/my-feature/
python3 .factory/workspace_setup.py --release  # free the slot
```

It is idempotent: the same workspace keeps the same slot. Ports are
`port_base + slot * port_block + offset` (defaults: 3000, 10, web 0, api 1).
The database URL comes from `workspace.database_url`. It writes a managed block
into `.env`, copying the base `.env` from your main checkout the first time.

In Orca, set the repository's worktree setup script to:

```
python3 .factory/workspace_setup.py
```

I did not generate an `orca.yaml`, because I could not verify its syntax. If
you use another tool that runs a command when it creates a worktree, point it
at the same script.

## Configuration

Everything is in `factory.json`. Defaults live in `.factory/factory_lib.py`;
your file overrides them (objects are merged, lists are replaced). Main keys:
`method`, `review`, `base_branch`, `protected_paths`, `append_only_paths`,
`required_layers`, `commands`, `runtime_logs`, `runtime_error_patterns`,
`traceability`, `risk`, `independent_review`, `workspace`.

Each command is `{"name": "...", "cmd": "...", "cwd": "optional/subdir"}`.

Default tools: Ruff, Pyright, pytest and Playwright for Python;
ESLint, Prettier, tsc, Vitest and Playwright for React. Change them in
`factory.json` for any other stack.

## Learning

`docs/lessons.md` ships with a few seed lessons. Agents add general lessons at
session close, written without project names. To reuse one in another project,
copy it into this repo's `lessons.md` by commit or pull request. Promotion is
manual on purpose: not every project lesson is general.

## Limits you should know

- **Traceability checks references, not test quality.** A test can mention
  `AC-2` and still test nothing. The green test suite and the optional
  independent review are what catch that.
- **The GitHub workflow is not tested here.** It uses `actions/checkout@v4`,
  `setup-python@v5`, `setup-node@v4` and `upload-artifact@v4`. Run it once and
  fix what your repo needs, especially the dependency-install step.
- **Orca's worktree hook is not tested.** A bug report says Orca's
  `ORCA_ROOT_PATH` and `ORCA_WORKTREE_PATH` variables were missing under WSL.
  The script falls back to git to find the main checkout.
- **Protected paths are enforced by CODEOWNERS and branch protection**, which
  you must turn on. Verify only reports them.
- **The independent reviewer is only as good as the command you give it.**
- No license is included. Add the one you want.

## Tests

```bash
python3 -m pytest tests -q      # 60 tests, needs git and pytest
ruff format . && ruff check .
```

The tests build throwaway git repos, install the framework into them and run
the real scripts. They use trivial commands (`true`), so they do not need ruff,
node or Playwright.
