# AGENTS.md — documentation (`docs/`)

Coding guidelines live in the root [`AGENTS.md`](../AGENTS.md); everything
here binds only files under `docs/`.

## What belongs in `docs/`

`docs/` holds **durable project knowledge** — documents that describe how the
system **is**:

| Directory | Holds |
|---|---|
| [`architecture/`](architecture/) | the pipeline, source tree, AST reference, invariants |
| [`kernel/`](kernel/) | per-module internals: lexer, parser, HIR, lowering, CppIR, ABI, each pass |
| [`reference/`](reference/) | compatibility, codegen conventions, runtime/ABI, scripts, pitfalls |
| [`syntax/`](syntax/) | per-feature Fortran → C++ mappings |
| [`project/`](project/) | build protocols and the operating procedure for each loop |

A document earns its place by staying true across runs. If re-running the
tests would change what it says, it does not belong here.

## Temporary research output goes in `docs/ignore/`

**Investigation results are not documentation.** A roster of currently-failing
cases, a root-cause clustering table, a per-round scan result, an audit, a
probe script, a ledger of "how many are red today" — these are snapshots of
the work in progress, not durable knowledge.

**Put them in [`ignore/`](ignore/), and nowhere else.** That directory is
listed in [`docs/.gitignore`](.gitignore), so nothing in it can be committed
by accident. Create a file there instead of in `reference/`, `project/`, or
anywhere else under `docs/`.

- `docs/ignore/` — temporary investigation output. **Never committed.**
- `$CLAUDE_JOB_DIR/tmp/` — scratch that does not need to survive the session.
- Everything else under `docs/` — tracked; it becomes repository documentation
  the moment it is committed.

A stale roster reads exactly like a current one, which is why none of them may
live in a tracked directory: `reference/dg-red-ledger.md` described 2371 red
cases long after the red set had shrunk to a fraction of that, and nothing in
the file said so.

The dividing line is **durability, not size**:

| Belongs in the repository | Belongs in `docs/ignore/` |
|---|---|
| `src/` fixes, `tests/` cases | a roster of red cases |
| `AGENTS.md` / `CLAUDE.md` rules | a root-cause clustering table |
| `docs/architecture/`, `docs/kernel/` — stable design | per-round measurement output, audits, probe scripts |

When a measurement drives a decision, the conclusion goes in the **commit
message**. That is the record that survives, and it is attached to the change
it justifies.

### Moving a file into `ignore/`

`git rm` the tracked original and place a copy under `ignore/`. Removing it
from tracking is the point — leaving it tracked while also copying it changes
nothing. Fix any link to it in the same commit, or the manual will point at a
file that no longer exists.

## Writing style

- Keep the documented facts verifiable. State what was **measured**, not what
  seemed plausible — the same rule the root `AGENTS.md` applies to root-cause
  claims applies here.
- When a document describes a mechanism, name the file and symbol that
  implements it, so a reader can check whether the description is still true.
- Do not duplicate `AGENTS.md` rules into `docs/`; link to them instead.

## Report what is true, not what pleases

The root [`AGENTS.md`](../AGENTS.md) §3 states this in full, and it binds here
more than anywhere: a document is where a wrong claim becomes durable.

- Never open with agreement, and never soften a finding to match what the
  reader appears to want.
- A later measurement beats an earlier statement — correct the document, and
  retract the old claim explicitly. Never leave two versions standing.
