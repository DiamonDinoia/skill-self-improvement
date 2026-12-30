# Changelog

## 0.4.1

Changes from the harness2 commits, issues and pull requests up to `68688175`.

- `si.py evidence` compares the effect of a lesson with the runs that it names. A lesson needs two runs with the change and two without it (harness2 #143, #178).
- `si.py evidence` does not count a run folder that has no trajectory (harness2 #143).
- Each run gets its own temp dir (harness2 #112). A stopped run is recorded as stopped, and an infrastructure fault is not a result (harness2 #110, #122).
- `Compose` searches the trajectories before it adds a prohibition (harness2 #199).
- A proposal retry keeps the permitted edits of the rejected attempt (harness2 #33).

## 0.4.0

- `si.py evidence` reads the last lessons entry and stops an adoption that does not cite a contrast run: a baseline probe, a candidate probe and `winner.diff`.
- Each adoption appends one lessons entry. A confounded contrast gives `NO_ENTRY` in place of a lesson.
- The session-end hook marks its proposals as leads. A proposal goes into a skill only through a loop run.

## 0.3.0

- `INSTALL.md` detects the environment and asks one batched question message with the detected defaults. It shows the plan. The agent acts after the user approves the plan.
- No self-fork: when the GitHub login owns `DiamonDinoia/skill-self-improvement`, the agent uses the existing clone.
- Codex CLI gets a link into `${CODEX_HOME:-$HOME/.codex}/skills` when that folder exists. That folder route is observed, not documented. The plugin route is the fallback.
- A harness plugin command runs only after the user approves the shown plan. Otherwise the agent prints it for the user.

## 0.2.0

- `install.sh` is replaced by agent install instructions in `INSTALL.md`.
- The agent installs the skill into its own harness by a link of the skill folder.
- The README tells the user to fork the repo, clone the fork, and tell the agent to follow `INSTALL.md`.

## 0.1.0

- First release.
