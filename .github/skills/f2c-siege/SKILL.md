---
name: f2c-siege
description: 'Deprecated alias redirected to edd-loop. Use edd-loop (scripts_v2/edd_loop.py / alforce_cli.py run edd) instead.'
user-invocable: false
---

# f2c-siege — Deprecated Redirect

This skill directory is kept only as a non-invocable migration notice. Use [`edd-loop`](../edd-loop/SKILL.md) instead.

- Authoritative outer-loop CLI: `python3 scripts_v2/alforce_cli.py run edd --config configs/f2c_<name>.json --action resume --fix --agent claude --keep-going`
- Gap extraction git contract: leave verified gap tests **untracked** under `tests/` and stop; orchestration (`u_et_commit_gap`) commits them with `ALForce-Unit:` attribution. Do **not** run git write commands manually during extraction.
