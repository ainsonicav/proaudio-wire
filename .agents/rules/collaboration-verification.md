# Collaboration & Verification Rules

## Verification Gate
- Run `python3 scripts/build.py` (or `py -3 scripts/build.py`) after source/template edits and verify generated outputs without errors.
- Never claim completion or passing checks without running verification after the final edit and observing actual output.
- Report exact file paths, commands run, and any skipped or unverified scope.

## Collaboration Protocol
- Separate **Research** (read-only), **Implementation** (scoped writes), and **Verification** (test/review) for multi-step tasks.
- Prevent conflicts: assign disjoint files or use isolated workspaces (`branch` / `share`) when running parallel agents.
- Include changed files, verification results, and open risks in every handoff.
