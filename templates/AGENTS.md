# Working rules (software factory)

Start every task by reading `docs/index.md`, then `docs/lessons.md`. The
method, the review setting and the checks are in `factory.json`.

## Task cycle

1. **Understand.** Read the docs before touching code. Check `docs/features.md`
   so you do not rebuild what exists.
2. **Task.** Work on a branch named `task/<id>`. The spec is
   `docs/tasks/<id>/spec.md`. Every acceptance criterion (`AC-1`, `AC-2`, ...)
   must be referenced by name in at least one test.
3. **Plan.** Write `docs/tasks/<id>/plan.md` with `status: proposed`. If the
   change touches more than one module, changes a schema or a public API, is
   hard to undo, or changes deploy configuration, stop and wait for a human to
   set `status: approved`.
4. **Build.** Change code and docs in the same change.
5. **Verify.** Run `python3 .factory/verify.py`. It must pass. Never say a
   change is verified unless you ran it and it passed.
6. **Close.** Update `docs/features.md` and `docs/tasks/<id>/log.md`. Add
   lessons that apply beyond this project to `docs/lessons.md`, in general
   terms, without project-specific names.

## Rules

- Do not grade your own work. Checks that need judgment go to a fresh agent
  through the verifier command, not to you.
- Do not edit protected paths on your own: `docs/vision.md`,
  `docs/architecture.md`, `docs/decisions/`, `docs/tasks/*/spec.md`,
  `docs/tasks/*/plan.md`, `factory.json`, `.factory/` and `.github/`. Propose
  the change as a diff. For a decision, add an ADR in `docs/decisions/` with
  `status: proposed`.
- Do not modify or delete existing tests. Add new ones.
- Do not skip, weaken or work around a check. If a check is wrong, say so and
  stop.
- Never push to the base branch. Open a pull request.
