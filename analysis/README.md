# analysis/

`repo-map.md` is the map of this repository: the main flows, the modules and the risky areas. It is what a new
person (or agent) reads before an intent or a change, so it has to match the code (D105).

- **Refreshed before each cycle** with the comprehend skill (`.claude/skills/comprehend/SKILL.md`), as its own
  commit at the start of the branch. The header names the base commit it was checked against.
- `tests/test_sdlc_kit.py` fails when a Python module in `prism/core`, `prism/engine` or `prism/connectors` is
  missing from the map, so a new module cannot slip in unmapped.
- Facts with file paths only. Design lives in `docs/`, decisions in `docs/decisions.md`, standards in
  `.claude/skills/`.
