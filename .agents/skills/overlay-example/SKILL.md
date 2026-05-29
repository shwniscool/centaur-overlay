---
name: overlay-example
description: Example overlay-provided skill. Demonstrates that skills under the overlay's .agents/skills are copied into the agent workspace at sandbox startup. Replace with real organization skills.
---

# Overlay example skill

This skill ships in the overlay image, not the base repo. At sandbox startup the
entrypoint copies `$CENTAUR_OVERLAY_DIR/.agents/skills` into the agent workspace,
so this becomes invokable like any base skill.

## When to use

Only as a wiring check — to confirm the overlay's skills directory is mounted and
copied. Remove or replace with real skills for your deployment.

## Steps

1. Confirm the overlay is mounted: `ls "$CENTAUR_OVERLAY_DIR/.agents/skills"`.
2. Confirm this skill was copied into the workspace skills path.
3. Report success, then point the user at real overlay skills.
