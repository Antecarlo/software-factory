# Lessons

Lessons that apply across projects. Write them in general terms, without
project-specific names, so they can be reused. Add new ones at the top.

Format: a short title, then what happened, then the rule.

## Do not trust an agent's claim that it verified

An agent can write "verified" in a commit message without running anything.
Rule: trust recorded results from a script that runs outside the agent's
control, not statements.

## Turn repeated corrections into checks

A rule written in prose is skipped sooner or later, by agents and by people.
Rule: when you correct the same thing twice, make it a lint rule or a test.
If it cannot be enforced, write it down as a lesson.

## Agents copy the patterns they find

The first patterns in a codebase are the ones every later change imitates, good
or bad. Rule: put strict checks (types, lint, tests, one verify command) in
place on day one, while the codebase is small.

## An agent must not grade its own work

An agent reviewing its own changes tends to approve them. Rule: verification
that needs judgment goes to a fresh agent that gets only the changes and what
to check.

## Keep code and docs in the same change

If code changes and docs do not, the next session works from stale
information. Rule: update the docs in the same change as the code.

## Parallel work needs more than separate worktrees

Worktrees separate files, but parallel tasks still collide on ports, databases
and environment files. Rule: give each workspace its own ports, database and
env file when it is created.
