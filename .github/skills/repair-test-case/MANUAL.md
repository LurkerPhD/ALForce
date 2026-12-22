# repair-test-case — Standalone Manual Operation

Use this procedure **only** when manually repairing a `skip` / `need_help` entry
outside Temporal `TddWorkflow`:

1. Inspect queue & report:
   ```bash
   python3 scripts_v2/alforce_cli.py status
   ```
   Read `tdd_log/<entry_id>_report.json` and `tdd_log/tdd_*_<entry_id>.log`.
2. Perform steps 2–4 of [`SKILL.md`](SKILL.md) (repair test infra only, verify
   `python3 scripts_v2/test.py run --no-sync <entry_id>` still FAILs for the
   intended reason without mutating the queue, commit `test: <entry_id> — test-infra fix`).
3. Reopen the entry in `.alforce/state.db` so TDD dispatches it again:
   ```bash
   python3 scripts_v2/tdd_loop.py --reopen <entry_id>
   ```
