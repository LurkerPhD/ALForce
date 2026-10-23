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

## Temporary research output never enters git or `docs/`

**Investigation results are not documentation.** A roster of currently-failing
cases, a root-cause clustering table, a per-round scan result, a probe script,
a ledger of "how many are red today" — these are snapshots of the work in
progress, not durable knowledge.

- Keep them in `$CLAUDE_JOB_DIR/tmp/` (or `$TMPDIR`), which is cleaned up with
  the job.
- Never `git add` one.
- Never write one under `docs/`.

`docs/` is tracked by git, so a file placed here becomes repository
documentation the moment it is committed, and a stale roster reads exactly
like a current one.

The dividing line is **durability, not size**:

| Belongs in the repository | Belongs in the job's tmp |
|---|---|
| `src/` fixes, `tests/` cases | a roster of red cases |
| `AGENTS.md` / `CLAUDE.md` rules | a root-cause clustering table |
| `docs/architecture/`, `docs/kernel/` — stable design | per-round measurement output, probe scripts |

When a measurement drives a decision, the conclusion goes in the **commit
message**. That is the record that survives, and it is attached to the change
it justifies.

## Writing style

- Keep the documented facts verifiable. State what was **measured**, not what
  seemed plausible — the same rule the root `AGENTS.md` applies to root-cause
  claims applies here.
- When a document describes a mechanism, name the file and symbol that
  implements it, so a reader can check whether the description is still true.
- Do not duplicate `AGENTS.md` rules into `docs/`; link to them instead.
