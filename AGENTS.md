# AGENTS.md — Behavioral Guidelines (root)

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

This file holds only what applies **everywhere in the repo**. Instructions that
bind one area live beside it and load when you work there:

| Area | File | What it governs |
|---|---|---|
| Transpiler | [`src/AGENTS.md`](src/AGENTS.md) | Pass architecture, IR layering, compiler invariants, root-cause discipline, the KB gate |
| Test cases | [`tests/AGENTS.md`](tests/AGENTS.md) | Reproduction-case requirements, test system, blacklist |
| Harness | [`scripts_v2/AGENTS.md`](scripts_v2/AGENTS.md) | The tools you must not reimplement, archiving/rebuild, generated-code freshness, efficiency criterion |
| C++ runtime | [`src/runtime/AGENTS.md`](src/runtime/AGENTS.md) | The four codegen constraints that bind every generated translation unit |

**Knowledge base:** any task touching Fortran syntax/types/intrinsics/I/O/ABI or
compiler/IR/pass architecture must search the `刀盾` KB first — the rule is in
[`src/AGENTS.md`](src/AGENTS.md), where it applies.

## The three layers (PDD / EDD / TDD)

ALForce is driven end to end by real projects, with no manual scheduling:
PDD brings in a real Fortran project and normalizes it into a build protocol
and a verification protocol; EDD converts it and distills every error into a
minimal reproduction case; TDD develops `src/` from that case set alone,
gated by full regression.

For how the layers work, the closed loop between them, and the mechanics of
each loop (the per-stem clean-transaction cycle, its invariants, commit
scoping, `config.json` templates) see:

- [`README.md`](README.md) — what the three layers are and how they mesh
- [`docs/project/workflows.md`](docs/project/workflows.md) — the operating
  procedure for each loop

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:

- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them — don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:

- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:

```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

## 3. Evidence-Based Reasoning Only

**Do not speculate. Every claim must be backed by a test.**

- Before stating a root cause, run a test that reproduces it.
- Before claiming a fix works, run the test that confirms it.
- **After every code modification, verify it compiles and runs correctly before moving to the next task.** Never batch multiple changes without intermediate verification.
- **A symptom disappearing is NOT proof of a fix.** Changing compiler flags, adding sleeps, or other incidental changes can mask the symptom without addressing the root cause. Always verify that the fix actually resolves the underlying problem, not just its observable effects.
- "I think" is not acceptable — show output, logs, or test results.
- If you cannot test, say so explicitly and explain why.

### No Root-Cause Claim Without a Minimal Reproduction

**This applies to EVERY class of problem — conversion, build, correctness, and
performance alike. There is no exception for "it's obviously the overhead of X".**

A stated cause is a conclusion, and a conclusion requires a minimal reproduction
case that demonstrates the mechanism. A plausible story about the code is not
evidence, and neither is correlation:

- **A measured difference is not a cause.** An A/B ratio proves the difference is
  REAL; it never says WHY. Reporting "X is slower" is a measurement; reporting "X is
  slower because of Y" is a claim, and it needs a reduction that shows Y.
- **A count that cannot account for the magnitude is not a cause.** "There are N more
  guard checks" does not explain a 17% regression unless N × per-check-cost ≈ 17%.
  Do the arithmetic before believing the story — and if it does not add up, the story
  is wrong, not the measurement.
- **Code that "looks like" the cause is not a cause.** Being able to point at the
  diff is the beginning of the investigation, not the end of it.

Until a minimal reproduction exists, the only permitted output is the measured fact
plus the next experiment. Never the explanation. If a claim was already stated
without one, retract it explicitly and say so.

### A check advancing is not evidence

If a failing case moves from `STOP 5` to `STOP 8`, nothing has been fixed. A later
assertion failing is not progress; only a semantic argument is. When the next run
fails deeper, ask what the construct MEANS — not what the assertion wants.

### Before moving a rule to another function

State **why it holds where it is**. Two functions of the same shape can promise
opposite things: a helper that returns a value may legitimately own a copy of its
input, while a function that rebinds a long-lived descriptor must not — same
guard, opposite lifetime, opposite correctness. Transplanting a guard because the
neighbour has one is how a copy masquerades as an association.

Performance work additionally requires an isolated micro-benchmark and a
full-corpus A/B — the exact requirement is in
[`scripts_v2/AGENTS.md`](scripts_v2/AGENTS.md) §Efficiency.

## 4. Never Relax the Author's Design Constraints

**The author's intent and test criteria are inviolable. If a constraint seems
overly strict, ask the author — never assume it can be relaxed.**

Never, without explicit authorization from the author:

- **relax a timeout** — `--timeout`, `--max-test-time`, benchmark timeouts;
- **weaken a PASS criterion** — accepting TIMEOUT or DIFF as "good enough" is a
  relaxation;
- **change benchmark or test-infrastructure parameters**;
- **pin an acceptance-plan total** or let a case be silently skipped because it
  could not be run — `FAIL: 0` means every DISCOVERED case ran.

The enforced form of these lives in [`tests/AGENTS.md`](tests/AGENTS.md); the
two are intentionally duplicated so neither is missed.

## 5. Language Conventions

**Git commits: English.** Both subject and body, no exceptions. This is a hard
rule and does not follow the language of the rest of the repository.

- Subject uses the existing prefix style: `fix:` / `refactor:` / `feat:` / `gap:` / `upd:`
- Why: consistent history and cross-language collaboration; no encoding/rendering
  problems in terminals, CI or log tooling; `grep` and scripted analysis stay reliable.
- A commit that violates this should be rewritten (`git rebase -i` reword) before
  it is merged.
- Attribution line: `Co-Authored-By: Claude Code <noreply@anthropic.com>`

**Everything else:**

| Artifact | Language |
|---|---|
| Python / C++ comments | English |
| `AGENTS.md` and `CLAUDE.md` files | English |
| Developer documentation under `docs/` | Chinese or English as already written |
| Test `.f` / `.f90` sources | Fortran |

## 6. Research Output Never Enters Git

**Temporary investigation results do not go into `git`, and do not go under
`docs/`.** This covers anything that is a snapshot of the work in progress
rather than durable project knowledge: a roster of currently-failing cases,
a root-cause clustering table, a per-round scan result, probe scripts, a
ledger of "how many are red today".

Keep them in `$CLAUDE_JOB_DIR/tmp/` (or `$TMPDIR`), which is cleaned up with
the job. Never `git add` one, and never write one under `docs/` — `docs/` is
tracked, and a file placed there becomes part of the repository's permanent
documentation the moment it is committed.

The dividing line is durability, not size:

| Belongs in the repository | Belongs in the job's tmp |
|---|---|
| `src/` fixes, `tests/` cases | a roster of red cases |
| `AGENTS.md` / `CLAUDE.md` rules | a root-cause clustering table |
| `docs/architecture/`, `docs/kernel/` — stable design | per-round measurement output, probe scripts |

A document that describes how the system **is** is durable. A document that
describes what the current run **found** is not. When a measurement matters
to a decision, put the conclusion in the commit message — that is the record
that survives.

## Documentation

| Read this | For |
|---|---|
| [`README.md`](README.md) | Project overview, quick start, the three layers |
| [`docs/architecture/README.md`](docs/architecture/README.md) | Pipeline, source tree, AST reference, test system |
| [`docs/kernel/`](docs/kernel/) | Per-module internals: lexer, parser, HIR, lowering, cpp-ir, ABI, each pass phase |
| [`docs/reference/compatibility.md`](docs/reference/compatibility.md) | ABI, compiler differences, type system |
| [`docs/reference/codegen.md`](docs/reference/codegen.md) | Code generation conventions |
| [`docs/reference/runtime-and-abi.md`](docs/reference/runtime-and-abi.md) | Runtime headers |
| [`docs/reference/scripts.md`](docs/reference/scripts.md) | Flag/usage reference for every script |
| [`docs/reference/pitfalls.md`](docs/reference/pitfalls.md) | Common pitfalls |
| [`docs/syntax/`](docs/syntax/) | Per-feature Fortran→C++ mapping |
| [`docs/project/workflows.md`](docs/project/workflows.md) | TDD / EDD / find_bad_apples operating procedure |
| [`docs/project/`](docs/project/) | Corpus build protocols |
| [`ROADMAP.md`](ROADMAP.md) | O1 optimization pipeline plan |
| [`.github/skills/`](.github/skills/) | Skill definitions per EDD layer |

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.
