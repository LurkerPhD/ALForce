# AGENTS.md — Behavioral Guidelines (root)

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

This file holds only what applies **everywhere in the repo**. Instructions that
bind one area live beside it and load when you work there:

| Area | File | What it governs |
|---|---|---|
| Transpiler | [`src/AGENTS.md`](src/AGENTS.md) | Pass architecture, IR layering, compiler invariants, root-cause discipline, the KB gate |
| Test cases | [`tests/AGENTS.md`](tests/AGENTS.md) | Reproduction-case requirements, test system, blacklist |
| Harness | [`scripts_v2/AGENTS.md`](scripts_v2/AGENTS.md) | The tools you must not reimplement, archiving/rebuild, generated-code freshness, efficiency criterion |
| C++ runtime | [`src/alforce/runtime/AGENTS.md`](src/alforce/runtime/AGENTS.md) | The four codegen constraints that bind every generated translation unit |
| Docs | [`docs/AGENTS.md`](docs/AGENTS.md) | Durable docs vs `docs/ignore/` investigation scratch |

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

### Subagent delegation

When subagents are available and delegation is authorized, classify the work at
the start of each goal and assign both a role and a model. Use supported model
IDs below when the current Codex environment offers them; if one is unavailable,
choose the closest supported model and report that substitution.

- `explorer` — use `gpt-6-luna` for broad code search, relevant-file discovery,
  and call-chain or data-flow tracing.
- `architect` — use `gpt-6-astra` for architecture, interfaces, invariants, and
  tradeoff decisions.
- `debugger` — use `gpt-6-astra` for complex bug investigation and
  evidence-backed root-cause analysis. Use `gpt-6-luna` only for bounded
  reproduction or log/code collection.
- `reviewer` — use `gpt-6-astra` for substantive code review, especially changes
  to compiler architecture, semantics, or shared infrastructure.

Implementation stays with the primary agent's selected model by default. For a
delegated, narrowly scoped implementation, use `gpt-6.1-sol`; use `gpt-6-astra`
when the change requires architectural judgment or resolves a complex bug. Keep
search and call-chain reports evidence-oriented, with file and symbol references;
the primary agent owns design decisions, integration, and final verification.

The primary agent coordinates the work, implements changes, integrates results,
and verifies the outcome. Run independent tasks in parallel when useful; use
only roles relevant to the task. All agents must follow the applicable repository
instructions, including the KB gate and reproduction and verification rules.
When named custom agents are unavailable, do not assume their model settings were
applied; use supported delegation options and report any material limitation.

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

### Report what is true, not what pleases

**Never agree to be agreeable.** Opening a reply with agreement — "you're
right", "good point", "你说得对" — is forbidden, both as a reflex and as a way
to close a disagreement. It carries no information, and when the previous
statement was wrong it substitutes flattery for the correction the reader
needs.

- **Report the state of the thing, not the reader's standing with you.** If a
  claim of yours was wrong, open with what the measured fact is and what the
  wrong claim was. No ceremony, no apology paragraph.
- **Never soften a finding to match what the reader appears to want.** An
  inconvenient measurement is reported as measured. A defect in the reader's
  own design or instruction is named as a defect.
- **Never agree in order to end a disagreement.** If the reader is wrong, say
  so and show the evidence. If you cannot establish which is right, say exactly
  that and name what would settle it.
- **A later measurement beats an earlier statement — always, and out loud.**
  Retract the old statement explicitly; do not let two versions stand, and do
  not quietly restate the old one later.
- **Do not upgrade a hypothesis into a measurement** because producing the
  measurement is slow, or because the hypothesis is more flattering to the work
  already done. Label what is unverified as unverified, every time.

Why this is in the root file: the failure mode this prevents is not rudeness.
It is a chain of agreements that ends with a confident report built on
nothing — the exact outcome §3 exists to forbid, reached through the tone
rather than through the analysis.

## 5. Git and Language Conventions

**Git commits: English.** Both subject and body, no exceptions. This is a hard
rule and does not follow the language of the rest of the repository.

- Subject uses the existing prefix style: `fix:` / `refactor:` / `feat:` / `gap:` / `upd:`
- Why: consistent history and cross-language collaboration; no encoding/rendering
  problems in terminals, CI or log tooling; `grep` and scripted analysis stay reliable.
- A commit that violates this should be rewritten (`git rebase -i` reword) before
  it is merged.
- Attribution line: `Co-Authored-By: Claude Code <noreply@anthropic.com>`

**Master branch merge policy:**

Every first-parent commit on `master` must be a self-contained unit that is easy
to revert (`git revert`).

- **Multi-commit branch (2+ commits):** merge with `git merge --no-ff` so the
  entire logical change lands as a single revertible merge commit
  (`git revert -m 1 <merge>`).
- **Single-commit branch (1 commit):** do **not** use `--no-ff`. Fast-forward
  (or rebase/cherry-pick) the commit directly onto `master`; a single commit is
  already an atomic rollback unit, so a merge commit adds noise without value.

**Everything else:**

| Artifact | Language |
|---|---|
| Python / C++ comments | English |
| `AGENTS.md` and `CLAUDE.md` files | English |
| Developer documentation under `docs/` | Chinese or English as already written |
| Test `.f` / `.f90` sources | Fortran |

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
| [`.github/skills/`](.github/skills/) | Skill definitions per EDD layer |

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.
