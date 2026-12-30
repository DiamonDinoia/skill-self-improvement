# Lessons

This file is append-only. Never edit an entry and never delete one.
When a lesson is wrong, append a new entry and write `Supersedes: L-NNN`
with the id of the wrong lesson. The old entry stays.

Each adoption appends one entry. Copy the block below, then change the fields.
The id is the next `L-NNN` number in sequence. The `Evidence:` line cites a
file of the run under `runs/RUN_ID/` of the data dir. When the contrast is
confounded, the body is the line `NO_ENTRY` and the reason.
`Effect:` is `helped`, `hurt`, `no observed effect` or `confounded`. A lesson needs
`helped` or `hurt`, with two or more runs that had the change and two or more that
did not. `With:` and `Without:` give paths in the run folder with spaces between them.
The other effects need `NO_ENTRY`, without the `With:` and `Without:` lines.
`python3 scripts/si.py evidence` stops an adoption when its entry breaks these rules.

    ## L-NNN

    Date: YYYY-MM-DD
    Evidence: runs/RUN_ID/winner.diff
    Effect: helped
    With: probes/g1 checkpoints/agg1
    Without: probes/baseline/base1 probes/d1
    Supersedes: none

    One lesson in one or two sentences. Name the change and the condition where it helps.
