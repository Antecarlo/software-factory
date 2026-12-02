# Project docs

This folder is the project's memory. People and agents read the same files.

## Read first

- [vision.md](vision.md): what this project is for.
- [architecture.md](architecture.md): how it is built.
- [features.md](features.md): what already exists.
- [decisions/](decisions/): why things are the way they are (one short ADR each).
- [lessons.md](lessons.md): lessons learned, reusable across projects.
- [tasks/](tasks/): one folder per task, with spec, plan and log.

## Who owns what

| Kind | Files | Who changes them |
|---|---|---|
| Canonical | vision, architecture, decisions, `spec.md`, `plan.md` | A human approves every change. An agent may propose a diff. |
| Working state | features, lessons, task `log.md` | The agent updates them directly. |
