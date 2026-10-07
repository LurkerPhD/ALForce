# AGENTS.md — Behavioral Guidelines + ALForce Reference

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## The three layers (PDD / EDD / TDD)

ALForce is driven end to end by real projects, with no manual scheduling:

| layer | official narrative | where |
|---|---|---|
| **PDD** — project-driven | keep bringing in real, mature Fortran projects as **raw corpora and the source of development demand** | **`ALCorpora`** (submodule, language-agnostic) |
| **EDD** — error-driven | from a Fortran project, identify the **compile/run errors f2c introduces** and extract them as **minimal reproduction cases** | this repo (`scripts_v2/`) |
| **TDD** — test-driven | from those cases, **drive the transpiler's own development** — no manual scheduling, answerable only to the case set | this repo (`tests/` → `src/`) |

Flow: a real Fortran project →(PDD normalizes it into a **build protocol + verification
protocol**) → EDD drives conversion on the project and isolates f2c's errors into **minimal
reproduction cases** (`tests/`) → TDD develops `src/` from those cases, gated by full
regression. **PDD lives in the `ALCorpora` submodule**; EDD/TDD are the flow engines here.

## 0. LLVM Pass Architecture — Design First

ALForce follows a **standard LLVM-style Pass pipeline**. All modifications must respect this architecture.

### Pass Pipeline

```
Fortran .f → Lex → Parse → parse.json (dict AST)
    → [42 Passes] → C++ .cpp/.h
       ├─ Phase 1: AST → typed HIR     (8 analysis passes)
       ├─ Phase 2: Cross-unit analysis (16 analysis passes)
       ├─ Phase 3: Flow & ABI          (8 analysis passes)
       ├─ Phase 4: Storage & Lowering   (6 transform passes)
       ├─ Phase 5: Post-lowering fixups (3 transform passes)
       └─ Phase 6: Emission            (1 emit pass)

Each Pass:
  1. Has a SINGLE responsibility (defined in `pipeline_def.py`).
  2. Lives in its OWN file under `src/passes/`.
  3. Reads/writes shared state via `PassContext` (LLVM-style AnalysisManager).
  4. Declares `requires` and `produces` for dependency tracking.
  5. Returns `PassResult` — never swallows errors silently.
```

### IR Layer Separation (LLVM-style)

```
dict AST ──[analysis]──→ HIR ──[lowering]──→ CppIR ──[emit]──→ C++ text
  │                       │                    │
  │ Fortran constructs    │ Fortran semantics  │ C++ semantics
  │ (parse output)        │ made explicit      │ (typed nodes)
```

**Three layers, three responsibilities. Never cross them:**

| Layer             | Can                                                                                    | Must NOT                                                              |
| ----------------- | -------------------------------------------------------------------------------------- | --------------------------------------------------------------------- |
| `src/passes/`   | Analyze AST/HIR, populate`ctx.*`, orchestrate lowering                               | Emit C++ syntax strings, build CppIR nodes directly                   |
| `src/lowering/` | Translate HIR→CppIR node-by-node (one Fortran construct → one CppIR construct)       | Do analysis (call graph, type inference), do CppIR-level optimization |
| `src/cpp_ir/`   | Represent C++ semantics (nodes, types, expressions), emit to text, analyze CppIR trees | Contain Fortran knowledge, reference HIR nodes                        |

### Rules for Any Modification

1. **Single-responsibility Pass**: Each file under `src/passes/` contains exactly ONE Pass class. No exceptions.
2. **No string-concatenated runtime names**: All Fortran→C++ function mappings live in `src/intrinsics.py` (`FORTRAN_INTRINSIC_TO_C`). Lowering and emitter reference this table — never hardcode `f2c::xxx` strings.
3. **CppIR nodes, not raw strings**: Lowering produces typed CppIR nodes (e.g. `CppWriteStmt`, `CppBinaryOp`). C++ syntax decisions live in `src/cpp_ir/emitter.py` only.
4. **Emitter is stateless**: Every `emit_*` function is a pure function. No mutable state shared between calls.
5. **Validation between stages**: `src/cpp_ir/validation.py` checks labels, types, and names. Validation errors are fatal (not warnings) — invalid IR stops the pipeline.
6. **No circular layer dependencies**: Lowering imports from `cpp_ir` and `abi`, never the reverse. Passes import from `lowering` and `cpp_ir`, never the reverse.
7. **Runtime naming convention**: `namespace f2c { void cexp(...); }` — no redundant `f2c_` or `fortran_` prefixes in the `f2c` namespace.
8. **Single source of truth — no extra collections**: The **only** semantic authorities are the scoped symbol table (`ctx.global_symbols`, name→attribute, per-unit scope) and the HIR itself. It is **forbidden** to build extra collections (project-wide unit-name sets, per-unit call-target sets, shadowed-variable sets, `_collect_*_var_names` re-scans, ...) that re-derive what the symbol table already answers — e.g. "is this name a procedure anywhere?" (`is_procedure`), "how is this name used in this unit?" (`used_as_function` / `used_as_variable` on the unit-scope symbol). Lowering must read these from the symbol table, never recompute them from the HIR. Deriving a name→attribute answer via a sidecar set is a scope-pollution patch by another name. (Exceptions: genuinely relational/cross-unit structures — call graph, EQUIVALENCE groups, COMMON layout, module-use maps — belong in `ctx.*` as dedicated pass-produced authoritative structures, not in the symbol table.) **Enforcement:** every ctx field a pass reads must be declared in that pass's `requires`/`produces` — `tests/unit/test_pass_dependencies.py` scans `ctx.X`, `ctx_pass.X` AND `self._ctx.X` spellings, and runs in every edd/tdd full regression. When a fact must be consumed by several passes, put its single traversal in `src/hir/` (e.g. the pre-lowering gate's unit-PARAMETER authority is `src/hir/params.py`) and have every consumer import it — never re-implement the walk in each pass.

### Analysis vs Transform vs Emit

| Pass type           | Reads              | Writes                                   | Example                                       |
| ------------------- | ------------------ | ---------------------------------------- | --------------------------------------------- |
| **Analysis**  | AST/HIR +`ctx.*` | `ctx.<field>`                          | `SymbolCollectorPass`, `FlowAnalysisPass` |
| **Transform** | HIR +`ctx.*`     | CppIR nodes in`ctx._cpp_units`         | `LowerToCppIRPass`                          |
| **Emit**      | CppIR nodes        | `.cpp`/`.h` text in `ctx._emitted` | `EmitPass`                                  |

### Pass Metadata (`requires` / `produces`)

**`produces` semantics (LLVM-style):** A pass must declare in `produces` every ctx field
it writes — whether by assignment (`ctx.X = ...`) OR by in-place mutation
(`ctx.X[key] = val`, `ctx.X.attr = val`).  In-place mutation IS writing.

**Phase 1 invariant:** After the AST→HIR bridge (`FortranASTToHIRPass`), the raw dict AST
is destroyed via `PassPipeline.purge_ast_after_n_passes=8`.  Any Phase 2+ pass that reads
`input_data` gets `None` and must fail.  The only pass permitted to access the raw AST
is `ast_to_hir.py`.  Enforcement: `test_only_ast_to_hir_reads_input_data()` in
`tests/unit/test_pass_diagnostics.py`.

### Compiler Invariants (must never violate)

The following invariants must hold at every point in the pipeline. Violating one
produces wrong output that is hard to locate — invariants are not wishes, they are
enforced by structure (memory teardown), interface (single accessor), and runtime
failure (crash when a reader touches purged state). Never "fix" a symptom in a way
that relaxes an invariant.

1. **Single source of truth** — Each layer has exactly one authoritative
   representation. After the AST→HIR bridge the raw dict AST is destroyed; never
   restore it or read `input_data` after Phase 1 (see Phase 1 invariant above).
   Never re-derive from HIR what the symbol table already answers (see "Rules for
   Any Modification" #8).
2. **ABI consistency** — Generated C++ must stay binary-compatible with Fortran
   callers at the machine level (Fortran passes by reference, so `int` args become
   `int*`). Never change parameter passing, name mangling, or type mapping outside
   `src/abi/` + `src/type_mapping.py`.
3. **Memory-layout consistency** — COMMON/EQUIVALENCE member offsets, padding,
   alignment and column-major array indexing must map to C++ byte-identically
   (gfortran vs ifort layouts differ). Never change COMMON layout or EQUIVALENCE
   anchor math without a gap test proving compiler parity
   (`equiv_common_anchor_overflow` was a one-byte anchor bug).
4. **Name resolution & mangling** — Every Fortran symbol maps to exactly one valid
   C++ identifier (case-insensitive, spaces removed, C++ keyword/macro escapes).
   Never hand-concatenate `f"{name}_"` in lowering; always route through
   `AbiTarget.mangle()`.
5. **Implicit typing determinism** — Without `IMPLICIT NONE`, types follow the
   standard first-letter rule; the same name resolves to one type within a scope.
   Never make implicit typing context-dependent beyond that rule.
6. **Side-effect visibility** — `SAVE`/static and by-reference state must be
   hoisted to static storage, never stack. Never reorder calls that mutate shared
   memory (`gap_equiv_static_retention` was a stack-vs-static bug).
7. **Source round-trip** — CppIR nodes carry the originating Fortran `SourceSpan`;
   diagnostics surface Fortran locations, not generated C++ lines.
8. **Type & symbol consistency** — Every expression has a well-defined type before
   it is consumed (Phase 1 typed HIR gate); every referenced name resolves to
   exactly one symbol entry. Never add a silent default for an unresolved reference.

Enforcement discipline: an invariant held by convention is not held at all.
Prefer (1) structural teardown, (2) single accessor per representation, (3)
runtime failure on purged/stale state — a regressed pass must fail loudly, not
silently read stale data.

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:

- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them — don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.
- Minimality is judged *within* the root-cause fix (§5): a smaller change that
  reads from a proxy instead of the semantic authority is not smaller — it defers
  the breakage to the next variant.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:

- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it — don't delete it.
- **Never touch the BLACKLIST.** The user controls it exclusively. Do not modify, comment/uncomment, or add/remove entries.

When your changes create orphans:

- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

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

## 5. Fix the Root Cause, Not Symptoms

**Never fix generated C++ directly. ALForce is the only correct fix point.**

- Generated `.cpp` files may be modified **only for quick hypothesis validation** — never as the final solution.
- The permanent fix **must always** be in `src/` (lexer, parser, passes, lowering, or runtime headers).
- Reason: generated code is ephemeral; regenerating from the same source must reproduce the fix.

### Root Cause = the semantic authority

"Root cause" means the fix reads from the single structure that **defines** the
Fortran semantics for that behavior — not from a proxy that merely agrees with
it on the current failing test. A proxy fix passes today and breaks on the next
variant; the authority fix passes both.

Before committing a fix:

1. Enumerate every root-cause hypothesis that satisfies the failing test.
2. If more than one survives, they must be distinguished: add a test that
   separates them, or pick the hypothesis derived from the semantic authority
   and explicitly name the others as proxies. Never commit the one that merely
   agrees with the test.
3. If the authority fix is larger than the proxy fix, that is not a reason to
   defer it — a proxy is a symptom fix by another name.

The authority lives in whatever layer defines that behavior: source syntax in
the lexer/parser, declaration/type semantics in the HIR (e.g. a COMMON
statement's member order), Fortran→CppIR mapping in lowering, C++ syntax in
the emitter, C++ runtime semantics in the runtime headers. "Fix at the root"
means at that layer — not that every fix is an HIR fix.

Worked example (a42a8): the F2C_COMMON member-order bug was fixed by reordering
bindings from the merged layout to the scope-insertion order. That was a proxy —
the authority is the unit's own COMMON statement (HIR). The next variant (adr:
type declarations preceding the COMMON statement) failed again. Asking "which
structure defines this layout?" at commit time, or adding a distinguishing test,
would have caught it.

## 6. Evidence-Based Reasoning Only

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

Performance work additionally requires: an isolated micro-benchmark that reproduces
the effect with the same direction and roughly the same magnitude, plus the full-corpus
A/B to confirm the fix moves the real number.

### Never Assume Generated Code Is Stale

**Check timestamps before claiming code is outdated.** The pipeline (`scripts_v2/run_pipeline.py`) and edd loop (`scripts_v2/edd_loop.py`) regenerate `.cpp`/`.h` files into `cpp_candidates/` whenever `src/` changes. If `cpp_candidates/<stem>.cpp` is **newer** than all files in `src/`, the generated code is current — do NOT suggest re-running the pipeline.

| Check                               | Command                                                                                            |
| ----------------------------------- | -------------------------------------------------------------------------------------------------- |
| Is generated code stale?            | `test cpp_candidates/mis/bound.cpp -nt src/passes/pipeline_def.py && echo current \|\| echo stale` |
| When was cpp_candidates last built? | `ls -lt build_nastran/cpp_candidates/_pipeline_done`                                             |

If `_pipeline_done` exists and is newer than `src/`, the pipeline output is synced. If `edd_loop.py` triggered a rebuild (you'll see "alforce .py modified → purging cpp_candidates" in its output), it already handled the update.

**Wrong assumptions waste time.** When investigating a BUILD_FAIL or DIFF, always check timestamps before speculating about version mismatches.

**`f2c_state.json` is the system state — do NOT touch it.** Only `edd_loop.py` (the edd loop process) may update this file.

Manual edits cause:

- Stale/Missing states → edd loop skips files or processes wrong ones
- Incorrect PASS markers → build failures from untested C++ files
- Lost progress → previous successful conversions need re-validation

If `f2c_state.json` becomes corrupted, the only valid fix is to delete it and let edd_loop.py regenerate from scratch with `--reset`.

## 7. Never Change Compiler/Platform Flags Speculatively

**Compiler flags are a design constraint, not a knob to tweak.**

- Fortran compiler flags (`-O2`, `-g`, `-i8`, `-r8`, `-fno-automatic`, etc.) affect numerical output, page ordering, and ABI compatibility.
- Changing them without verifying the impact on ALL benchmark tests is forbidden.
- If a flag change seems necessary, first verify that the current flags work by running the full benchmark suite, then change and re-verify.
- Document the flag change with its justification and verification results.
- This rule applies equally to C++ compiler flags and linker flags.

## 8. No Hardcoded Special Cases

**Generic logic only. Never branch on specific variable names, block names, or file paths.**

- No `if x == 'zzzzzz'` or similar checks against specific Fortran identifiers.
- No `if filename == 'foo.f'` — the transpiler must work for any input.
- If a pattern seems to need a special case, generalize the logic instead.
- Exception: compiler/platform ABI differences (gfortran vs ifort) are legitimate — they reflect real external constraints.

## 9. Never Relax the Author's Design Constraints

**The author's intent and test criteria are inviolable.**

- Do not relax timeout thresholds (`--timeout`, `--max-test-time`, benchmark timeouts).
- Do not weaken PASS criteria (e.g., accepting TIMEOUT or DIFF as "good enough").
- Do not change benchmark or test infrastructure parameters without explicit authorization.
- NASTRAN benchmark must always show `FAIL: 0` with `TOTAL` equal to the number
  of cases the plan discovers (measured at 132; see below why it moved off 129) —
  no exceptions.
- If a constraint seems overly strict, ask the author rather than assuming it can be relaxed.

## 10. TDD-Driven: No Change Without a Failing Test Case

**All alforce modifications must originate from actual runtime errors encountered in real use. Every fix starts with a minimal, committed test case.**

Before modifying ANY file under `src/`:

1. **Find the failure in actual use** — a build error, runtime crash, or DIFF from a real project (e.g., NASTRAN-95 incremental conversion).
2. **Isolate a minimal test case** under `tests/` that meets ALL of:
   - ✅ Fortran version builds and runs correctly with gfortran/ifort, exits without error
   - ✅ Uses stdout/screen output to demonstrate whether the functionality is correct
   - ✅ Current alforce fails on conversion, build, run, or DIFF for this case
   - ✅ The test can be a single `.f` file or a multi-file directory, as needed
3. **Commit the failing test case alone** — `git add tests/<name>.* && git commit -m "gap: <description>"`
4. **Only then modify `src/`** — changes must be limited to making the newly-added test PASS. Before committing the fix, run the semantic-authority check in §5: the fix must read from the structure that defines the behavior, not a proxy that merely agrees with the test. Never directly modify the external project files (NASTRAN-95, etc.) that triggered the discovery.
5. **Full regression** — `python3 scripts_v2/test.py run` must show 0 FAIL, 0 new DIFF.
6. **Commit the fix separately** from the test case.

**alforce development and external project engineering are decoupled.** The transpiler improves through isolated, reproducible test cases — not by patching generated code or tweaking external project sources.

**Rationale:** This ensures every fix is general, verifiable, and prevents regressions. Without a committed test, a "fix" is just speculation.

## 11. Git Commit Messages Must Be in English

**所有 git commit 消息必须使用英文**（subject 与 body 均不可含中文）。这是硬性规范，不随仓库其他内容语言变化。

- subject 使用现有前缀风格：`fix:` / `refactor:` / `feat:` / `gap:` / `upd:` 等
- 理由：
  1. 仓库历史的一致性与跨语言协作（未来可能引入不讲中文的贡献者）
  2. 避免中文在终端、CI、日志工具中的编码/渲染问题
  3. 便于 grep / 脚本化分析 commit 历史
- 不符合规范的 commit 应被改写（如 `git rebase -i` reword）后合并

---

## 🧠 Knowledge Base Retrieval (External RAG — use FIRST)

A local knowledge base **刀盾** (`kb_rag` MCP server) holds compiler/transpiler reference docs
(Fortran standard, C++ Core Guidelines, gfortran manual, LLVM/compiler architecture).
**When a task touches any of these topics, search the KB BEFORE writing code:**

- Fortran syntax / types / intrinsics / I/O  → `search_kb("刀盾", "<query>")`
- C++ codegen best practices / type mapping / ABI → `search_kb("刀盾", "<query>")`
- Compiler/IR/pass architecture → `search_kb("刀盾", "<query>")`
- Numerical precision / ABI compatibility rules → `search_kb("刀盾", "<query>")`

**How to use:** call the `kb_rag` MCP tool `search_kb` with kb=`刀盾` to retrieve relevant
chunks with source/line citations. Use `answer_question` for a synthesized answer.
Treat retrieved chunks as authoritative references for the semantic layer.

### Mandatory rule

Before **modifying `src/`** or working on Fortran syntax / types / intrinsics / I/O / ABI /
compiler or IR / pass architecture tasks, you **MUST first call**
`search_kb("刀盾", "<query>")` — otherwise you may not start writing code or making changes.
If the `kb_rag` MCP service is unavailable (connection failure), you must explicitly state
"KB unavailable" before continuing.

---

## 📚 Technical Reference (RAG)

| Layer             | Doc                                               | Content                                                        |
| ----------------- | ------------------------------------------------- | -------------------------------------------------------------- |
| **Top**     | [`docs/architecture/README.md`](docs/architecture/README.md)   | Pipeline, source tree, test system                             |
|                   | [`docs/reference/compatibility.md`](docs/reference/compatibility.md) | ABI, compiler differences, type system                         |
| **Mid**     | [`docs/reference/codegen.md`](docs/reference/codegen.md)             | Code generation conventions                                    |
| **Tools**   | [`docs/reference/scripts.md`](docs/reference/scripts.md)             | Script flag/usage reference (test, tdd, edd, build, benchmark) |
| **Bottom**  | [`docs/syntax/`](docs/syntax/)                   | Fortran syntax → C++ mappings (grouped by feature)            |
| **Project** | [`docs/project/`](docs/project/)                 | NASTRAN-95 build, edd loop workflow                            |
| **Ref**     | [`docs/reference/`](docs/reference/)             | Quick reference, common pitfalls, **MYSTRAN / LAPACK perf baselines + rules** (`mystran-perf-baseline.md`, `lapack-perf-baseline.md`) |
| **Skills**  | `.github/skills/`                               | Skill breakdown for each EDD layer                             |

---

## 🔁 EDD Cycle: Per-Stem Clean-Transaction Flow

Each EDD cycle treats one stem as an **atomic transaction**: start clean → extract gap →
commit/lose test → fix src → commit fix → verify. Only the current stem's uncommitted
files exist at any moment; everything else is committed.

```
┌────────────────────────────────────────────────────────────────┐
│  ① start: working tree is CLEAN (no uncommitted changes)     │
└────────────────────────┬───────────────────────────────────────┘
                         ▼
┌────────────────────────────────────────────────────────────────┐
│  ② FAIL on stem N — enter --fix flow                          │
│     ✓ EDD loop never modifies src/                             │
└────────────────────────┬───────────────────────────────────────┘
                         ▼
┌────────────────────────────────────────────────────────────────┐
│  ③ error-to-test: agent creates test case(s) in tests/     │
│     (uncommitted, only this stem's gap_* files)               │
└────────────────────────┬───────────────────────────────────────┘
                         ▼
┌────────────────────────────────────────────────────────────────┐
│  ④ verify test cases:                                         │
│     ├─ PASS: git add + git commit (tests/ only)               │
│     └─ FAIL: delete all gap_* files, retry or abandon         │
│     Result: tests/ is clean again (committed or discarded)    │
└────────────────────────┬───────────────────────────────────────┘
                         ▼
┌────────────────────────────────────────────────────────────────┐
│  ⑤ tdd fix: agent modifies src/ (uncommitted)                 │
│     ✓ tdd_loop must NOT modify tests/                          │
│     ✓ tdd_loop guarantees no regression (0 FAIL, 0 DIFF)       │
└────────────────────────┬───────────────────────────────────────┘
                         ▼
┌────────────────────────────────────────────────────────────────┐
│  ⑥ verify fix:                                                │
│     ├─ tdd_loop PASS (all tests pass) → git add + git commit  │
│     └─ tdd_loop FAIL or tests/ dirty → rollback src/, abandon │
│     Result: src/ is clean again (committed or rolled back)    │
└────────────────────────┬───────────────────────────────────────┘
                         ▼
┌────────────────────────────────────────────────────────────────┐
│  ⑦ reconvert (if src/ changed) → build → benchmark → next     │
│     Result: working tree is CLEAN → back to ① for next stem   │
└────────────────────────────────────────────────────────────────┘
```

### Invariants (enforced by code)

| Point                | Invariant                                                                                       | Enforcement                                                |
| -------------------- | ----------------------------------------------------------------------------------------------- | ---------------------------------------------------------- |
| Loop start           | No uncommitted changes in`tests/`, `src/`, or elsewhere                                     | `_git_status_all()` check, abort if dirty                |
| After error-to-test  | Agent must not modify`src/`, NASTRAN source, `build_nastran/`, or existing `tests/` files | `_git_status_all()` → Verify A block (rollback + retry) |
| Invalid test cleanup | All`gap_{stem}*` files removed on verify fail                                                 | Glob cleanup in retry loop + after exhaustion              |
| Gap commit           | Only`tests/gap_{stem}*` files are committed                                                   | `git add` scoped to gap paths                            |
| After tdd            | `tests/` must not be modified/deleted (no weakening); **NEW variant test files allowed** — the fixer's discriminating variant, committed separately via `commit_gap_variant` | `git_guard_check` rejects modified/deleted, preserves untracked |
| Fix commit           | Only`src/` changes are committed                                                              | `git add` scoped to `src/` paths                       |
| Reconvert            | Triggered automatically when`src/` content changes                                            | `_snapshot_src_files()` mtime diff                       |

### One commit, one layer

A single commit must never mix test cases and src/ fixes:

- `gap: <stem> — <reason>` — only `tests/gap_{stem}*` files
- `fix: <stem> — <reason>` — only `src/` files

### No shortcut

Bypassing this sequence produces untested, non-general fixes.

### Templates in `config.json`

`config.json` encodes the EDD flow (prompt templates + agent profiles).
Full key table and `--agent` semantics → [`docs/reference/scripts.md`](docs/reference/scripts.md#configjson-templates).

## 🛠 Script Reference — DO NOT REIMPLEMENT

**Never write ad-hoc build/run scripts.** Use these existing tools; they handle edge cases, flag combinations, and error recovery correctly.
**Testing rule (hard):** Never write a self-made script to run tests (batch convert/compile/diff loops are forbidden). All test verification — single test or subset — MUST go through `python3 scripts_v2/test.py` (use `--filter` / positional names / `--fc` / `-i` to scope it). Manual compile-and-run of generated code is allowed only as an intermediate diagnostic, never as the regression gate.

Full usage & flags for every script → [`docs/reference/scripts.md`](docs/reference/scripts.md).

### Archiving the complete state of a version

A measured number is uninterpretable without the state that produced it, and
the build directories are purged by the next run. `scripts_v2/archive_state.py`
therefore captures **everything** a run consisted of, into
`benchmarks/history/<stamp>_<rev>[_label]/`:

| Captured | Why it is needed |
|---|---|
| binaries (`mystran_curr`, `nastran_curr`, ...) | what was actually measured |
| `<proj>_cpp_candidates.tar.zst` | the generated C++ — what you diff between revisions |
| `<proj>_f2c_state.json` | which stems were C++ (full-C++ baseline is 1964 PASS) |
| `src.tar.zst` | the compiler's `src/`, incl. `runtime/` headers the generated code includes |
| flags (from the build's `CMakeCache.txt`) | how it was compiled |
| `uncommitted.diff` | a **dirty** tree's version — it has no commit id at all |
| `META` | revision, digests, timings, ratios, gate verdict |

`cpp_candidates` + `src` are together *sufficient* for a full-C++ build:
`scripts_v2/rebuild_from_archive.py` reconstructs one in a scratch tree.

```bash
python3 scripts_v2/archive_state.py                  # after a gate run (the gate does this)
python3 scripts_v2/archive_state.py --list           # timings index
python3 scripts_v2/archive_state.py --list-sources   # what each archive holds
python3 scripts_v2/archive_state.py --prune-behind all_pass   # drop superseded archives
```

### Building a version that is not the current tree — the only allowed way

**With `rebuild_from_archive.py` available, writing any manual/ad-hoc build
script is forbidden.** Three jobs, one tool:

```bash
# 1. inspect a version's sources
python3 scripts_v2/rebuild_from_archive.py --list
python3 scripts_v2/rebuild_from_archive.py --rev <rev> --cat EMG4/MITC4.cpp
python3 scripts_v2/rebuild_from_archive.py --diff <revA> <revB> [--full]

# 2. reproduce a version, quickly and identically
python3 scripts_v2/rebuild_from_archive.py --rev <rev> [--verify]

# 3. try a temporary manual edit to the generated C++, then build it
python3 scripts_v2/rebuild_from_archive.py --rev <rev> --extract-only
$EDITOR /tmp/f2c_rebuild/cc/mystran/<subdir>/<STEM>.cpp
python3 scripts_v2/rebuild_from_archive.py --rev <rev> --build-only
```

Job 3 is the supported substitute for every hand-rolled build: the scratch
tree persists, `--build-only` reuses it so edits survive, and the diff against
the archive is written to `<scratch>/manual.diff` so a temporary version — a
version with no commit id — stays recoverable. Use `--reset` to discard edits.

Three rules these tools enforce, each learned from a silent failure:

* **Content, not revision, decides identity.** Every archive is addressed by a
  digest of the generated tree and of `src/`. A revision is not enough: a
  dirty tree has no revision at all. Materialization re-extracts and re-checks
  the digests, so an archive that is not a faithful copy fails loudly.
* **A build must not silently use the main tree's runtime.** The build derives
  its runtime include path from its own location, so
  `scripts_v2/edd/generic_builder.py --project-root <dir>` exists to repoint it.
  Without it a build outside the checkout compiles against this checkout's
  `src/` and the result is *not* the archived binary.
* **`--cpp-candidates` only takes effect together with `--f2c-state`.** Given
  alone, `main()` takes the pure-Fortran path and produces a plausible
  pure-Fortran binary with no error. Likewise the generated tree must be in
  subdirectory layout, not flat, or every stem logs "*.cpp not found" and
  silently falls back to Fortran. Verify a rebuilt binary by size (~21MB C++
  vs ~6MB Fortran) and `nm -C | grep -c 'f2c::'`, never by "it built".

Sanity check that the whole chain is honest: a rebuild of an archived
revision reproduces the archived binary — `edd_loop` reports `build hash:
<sha>` and it matches `mystran_sha` in `benchmarks/history/index.tsv`.

## 📖 Project Reference

### Most Common Commands

| Task | Command |
|------|---------|
| Full regression test | `python3 scripts_v2/test.py run` |
| 4-byte only | `python3 scripts_v2/test.py run -i 4` |
| 8-byte only | `python3 scripts_v2/test.py run -i 8` |
| Run + generate todo_v2.yml | `python3 scripts_v2/test.py update` |
| Summarize saved results | `python3 scripts_v2/test.py report` |
| Single test | `python3 scripts_v2/test.py run <test_name>` |
| Filter tests by name | `python3 scripts_v2/test.py run --filter <substring>` |
| Convert Fortran→C++ | `pypy3 scripts_v2/run_pipeline.py <path>` |
| Build pure Fortran NASTRAN | `./scripts_v2/build_nastran_manual.sh` |
| EDD loop (incremental replacement) | `pypy3 scripts_v2/edd_loop.py resume -c <config>.json -a edd` |
| Run a corpus's acceptance plan | `python3 -m scripts_v2.edd.bench_cli build_nastran` (`--case ID`, `--list`, `-x <exe>`) |
| Auto-TDD loop | `python3 scripts_v2/tdd_loop.py` (backend from `config.json["agent"]`) |

> **⚠️ 关于 `-i`：** `-i 4` = 只跑 4-byte 整数。并行度没有开关 —— `test.py` 恒用全部逻辑核。

### Compiler & Build Flags

- Default: all 4 configs (ifort+gfortran × i4+i8); filter via `--fc` / `-i`
- Default C++ compiler: **g++**
- Cached Fortran outputs: `tests/cache/<name>_ifort_i4.txt`, `tests/cache/<name>_gfortran_i8.txt`, etc.

### Pipeline

```
discover → survey → preproc → parse → fallback → analyze → transform →
generate → package
```

The transform stage runs the canonical 38-pass pipeline
(`src/passes/pipeline_def.py`). Pipeline intermediates use `__type__`
discriminator JSON with `NodeType` integer enum. JSON intermediates are
incremental — resume from any step.

### Source Tree

```
src/
├── ast_nodes.py        @dataclass AST nodes, NodeType enum, intrinsic table
├── intrinsics.py       Fortran→C++ runtime function mapping (single source)
├── pipeline.py         Pipeline orchestrator
├── pipeline_utils.py   Shared utilities
├── lexer/              Dual-mode: fixed-format (.f) / free-format (.f90)
├── parser/             Recursive-descent + Pratt expression parser
├── hir/                Typed HIR nodes (HirUnit, HirStmt, HirExpr, HirSymbol)
├── cpp_ir/             CppIR nodes, expressions, types, emitter, analysis
├── passes/             Analysis/lowering passes (1 file per pass)
│   └── pipeline_def.py Canonical pipeline — single source of truth
├── lowering/           HIR→CppIR lowering, by domain:
│   ├── expr_hir.py     HIR expression → CppExpression
│   ├── stmt_hir.py     HIR statement → CppStatement
│   ├── call_hir.py     HIR call → CppStatement (ABI wrapping)
│   ├── decl_hir.py     Implicit declaration generation
│   ├── common_hir.py   COMMON block bindings
│   ├── io_hir.py       I/O → CppWriteStmt / CppReadStmt
│   ├── equiv_hir.py    EQUIVALENCE alias generation
│   └── entry_hir.py    ENTRY point lowering
├── abi/                ABI adaptation (calling conventions, name mangling)
├── runtime/            Header-only C++ runtime (MATMUL has a CBLAS path + a portable kernel)
└── steps/              S1–S7 pipeline step scripts

scripts_v2/
├── run_pipeline.py     Pipeline entry point
├── test.py             Test runner v2
├── tdd_loop.py         TDD repair loop
├── edd_loop.py         EDD loop engine (1-by-1 incremental replacement)
└── build_nastran_manual.sh  Pure-Fortran NASTRAN build

tests/                  900+ test cases (.f/.f90 files + multi-file dirs)
├── e2e_single/         Single-file tests
├── e2e_multi/          Multi-file tests
├── unit/               Python unit tests
├── cmake/              CMake modules + diff scripts
└── blacklist.json      Known unsupported patterns (do NOT fix — user-controlled)
```

### Runtime Library (header-only)

| Header | Purpose |
|--------|---------|
| `common.h` | Type aliases (`f2c_integer`, `f2c_real`), platform macros |
| `fortran_string.h` | Fixed-length `f2c_string<N>`, space padding, 1-based slicing |
| `intrinsics.h` | SIGN, DIM, MOD, MODULO, NINT, AINT, etc. |
| `array.h` / `array_v2.h` | Multi-dimensional arrays, column-major, 1-based |
| `common_manager.h` | COMMON block memory |
| `unit_manager.h` | I/O unit management |
| `write.h` / `stop.h` / `io.h` | I/O statement implementations |
| `array_intrinsics_v2.h` | `MATMUL`/`TRANSPOSE`; MATMUL has two kernels — a portable ikj loop (default) and a CBLAS path (`cblas_s/d/c/zgemm`) that `-DF2C_NO_BLAS` disables |

### MATMUL: why the corpora do NOT link a BLAS

`3rd/openblas/` is vendored and the e2e suite links it, but **the three corpora
do not** — their configs carry `-DF2C_NO_BLAS` in `policy_flags`, so every
element type takes the portable kernel. Measured on MYSTRAN (485 cases), same
tree, only that flag changed:

| MYSTRAN, all-C++ | result | CPU time |
| --- | --- | --- |
| OpenBLAS (`libopenblasp`, pthreads) | **FAIL — 23 DIFF** | **358.7s** |
| portable kernel | **PASS — 485/485** | **52.8s** |

(The 52.8s is before the storage fix described below; the same build measures
51.1s afterwards. Either way the comparison is the same order — a threaded
foreign BLAS is 6.8× slower *and* wrong.)

#### The storage change also cost ~5%, and the fix was in the container

Replacing `arr`'s `Eigen::Matrix` storage with `std::vector<T>` left the
`_data.resize(s)` calls unchanged — but **the two containers do not mean the
same thing by `resize`**. `Eigen::Matrix::resize` leaves a dynamic matrix's
coefficients alone; `std::vector::resize` VALUE-initializes them, i.e. memsets.
So every whole-array operator's temporary got zeroed pointlessly.

Nothing caught it: Fortran does not promise a fresh array is zeroed, and the
one path that needs zeros (a DATA initializer's unmentioned elements) fills
them explicitly — so correctness stayed green. It showed up only as
`__memset_avx512_unaligned_erms` at **2.2% of cycles** in a symbol profile, and
as 47.9s -> 52.2s on MYSTRAN. `arr` now uses a `_no_init_allocator` whose
`construct` default-initializes; cycles went 1.0855x -> **1.0519x** and
instructions 1.0588x -> **1.0361x** against the Eigen baseline (a later
`__restrict` fix took these to 1.0506x and 1.0323x, and replacing the container
see the end state table below).

#### Where MYSTRAN's remaining regression actually is, and why closing it cannot reach the line

Fresh symbol-level attribution at the current revision (attributed +3.142e9 vs
measured +3.109e9 instructions):

| Δ(1e9 instr) | share | symbol |
| --- | --- | --- |
| +1.275 | 41% | `std::vector<double, _no_init_allocator<double>>::_M_default_append` |
| +0.653 | 21% | `elmoff_` |
| +0.448 | 14% | `operator new(unsigned long)` |
| +0.409 | 13% | `f2c::operator+<fortran_array<double,2>::slice_view<2>, arrs_section_scalar_op<...>>` |
| +0.393 | 13% | `mitc4_covariant_strain_direct_interpolation_::{lambda}` |
| +0.238 | 8% | `mitc_transform_b_` |

`elmoff_`'s generated source is byte-identical between the two builds, so its
+0.653e9 is a SYMPTOM of the runtime change inlining into it, not a separate
cause — read the table as "the owning path" (the first three rows, ~55%) plus
"section arithmetic" (the last three).

**Three hypotheses about the owning path were refuted by measurement. Do not
re-try these; each cost a rebuild to kill.**

1. "Make `construct` truly empty for a trivially default-constructible `T` and
   the compiler will delete the loop" — FALSE, and now measured on the corpus,
   not just in a probe: instructions ratio stayed at **1.0330** (identical to
   the digit) and wall-clock at 50.484s. Disassembling both variants side by
   side shows no difference either; `double`'s loop is already gone. **The
   1.275e9 charged to `_M_default_append` is NOT a removable construct loop**,
   whatever else it is.
2. "Give `arr`'s copy constructor a memcpy fast path instead of letting
   `std::vector` copy through the allocator's per-element `construct`" —
   implemented and KEPT (it is worth ~0.005 on wall-clock, 1.047 -> 1.042) but
   it did not move instructions at all (1.0322 -> 1.0330, inside noise). The
   path is real; it is not where the 41% is charged.
3. **"Most of the delta is `_M_default_append`, so a container change can
   reclaim it" — also wrong, and this one matters most.** `f2c::array<T,N>` IS
   `arr<T,N>` (pinned by `static_assert` in `array_dispatch.h`), and the
   generated code of `elmoff_` uses `f2c::array<f2c_r8,2>` twelve times. Its
   instructions rose **5x** while its source stayed byte-identical and its
   symbol grew only 4.5% (0x79cf -> 0x7f46) — so that growth is an inlined
   owning construction, and the same is true of the section-arithmetic group
   (`operator+<slice_view,...>` calls `_arr_ew_add`, which constructs an
   `arr`). **The owning path is therefore spread across most of the table, not
   55% of it, and the earlier 55/40 split in this document was wrong.**

**The arithmetic is why this stopped.** Zeroing the `_M_default_append` term
entirely would leave ~**1.025** — still outside the 1.02 line — because the
section-arithmetic group (~40%) is unaffected by anything done to the
container. Closing that needs expression templates for the section operators,
so that `sec * a / b` keeps one fused walk instead of materializing per
operator; that is a new runtime layer, and it is the only remaining lever.
#### A raw-buffer storage was implemented, measured, and REJECTED

`arr`'s storage still is `std::vector<T, _no_init_allocator<T>>`. A raw buffer
(`_buf<T>`, exposing the same subset so no call site changed) was built to
remove `_M_default_append`'s per-element `construct` loop, which
libstdc++ keeps only for `std::allocator`. It did what it was for — MYSTRAN's
instruction ratio went 1.0361 -> 1.0166 — but it is **a net loss across the
corpora**, so it is not in the tree:

| corpus | archived | with `_buf` | ratio |
| --- | --- | --- | --- |
| MYSTRAN | 48.614s | 49.44s | 1.017 |
| **NASTRAN** | **3.059s** | **4.22-4.30s** | **1.39** |

NASTRAN's loss is not the copy path (adding a `memcpy` fast path for trivially
copyable `T` did not move it) and its whole 132-case benchmark executes only
~40e6 instructions, so it is not where a per-element loop could matter. Two
things about it are worth keeping:

* **`resize` must grow only when the CAPACITY runs out.** A first version
  reallocated on every size change; that crashed **every one of the 485
  MYSTRAN cases** with SIGSEGV inside an unrelated `std::string` routine — the
  heap-corruption signature of a stale pointer written through, because `arr`
  hands out `_p`/view pointers into this buffer and a shrink moved the storage
  out from under them. std::vector's shrink keeps the address; so must any
  replacement.
* The decision to stop was made on the corpus A/B, not on the instruction
  count that looked good. Trading 39% of one corpus for 2 points of another is
  not a fix.

**A NOTE ON THE 39%**: it is NOT explained by `_M_default_append`. A raw buffer
with the same capacity-tracking semantics isolates that term, and removing it
still left NASTRAN at 4.29s. It is the same order as the 31.5% layout effect
documented under "Global 64-byte function alignment" — a different object type
changes inlining and function placement everywhere. Until someone measures
which one it is, treat "NASTRAN regressed under `_buf`" as the fact and the
mechanism as open.

The residue is not layout luck — instructions really rose 3.2%, and a symbol-level
attribution over a full MYSTRAN deck accounts for the delta almost exactly
(+3.490e9 attributed vs +3.486e9 measured at the pre-`__restrict` revision):

| Δ(1e9 instr) | symbol |
| --- | --- |
| +1.090 | `std::vector<double, _no_init_allocator<double>>::_M_default_append` |
| +0.657 | `elmoff_` |
| +0.595 | `f2c::operator+<fortran_array<double,2>::slice_view<2>, arrs_section_scalar_op<...>>` |
| +0.544 | `mitc_transform_b_` |
| +0.516 | `mitc4_covariant_strain_direct_interpolation_::{lambda}` |
| +0.470 | `operator new(unsigned long)` |
| −0.974 | `dgemv_` |

Neither build shows a matmul kernel above 0.03% — this is not MATMUL.

#### `__restrict` on the element-wise loops is required, and `-fno-strict-aliasing` is why

The whole-array operators were rewritten as plain element loops
(`rp[i] = ap[i] OP bp[i]`). Under the project's mandatory
`-fno-strict-aliasing` (the `void*` ABI needs it) the compiler may not assume the
destination does not alias an operand, so the naive form compiles to **scalar**
`movsd`/`addsd`. Holding the three pointers in `__restrict` locals restores
`movupd`/`addpd` — verified by disassembling both forms side by side. The
promise is true by construction: `r` is an owning array this operator just
allocated.

That is worth 0.37e9 instructions on MYSTRAN (instructions ratio
1.0361 -> **1.0323**). There is no `restrict` where the operand IS the
destination (the accumulators' `to_arr()`), and none should be added.

**The `_M_default_append` term is a defect of `_no_init_allocator` itself**, and it
is worth knowing before anyone tries to reclaim it: libstdc++ keeps its bulk
`__uninitialized_default_n` path only for `std::allocator`, so ANY custom
allocator drives `vector::resize` through a per-element `construct` loop. Ours is
a no-op per element, but the loop still executes — 1.09e9 instructions of doing
nothing. `arr(dims)` resizes an empty vector, so every owning construction takes
the growing path and runs that loop once. The disassembly has no fill
instructions left, so this is purely the loop's own overhead.

**Do not read that as "replace the container and the regression goes away."**
Removing the loop entirely would leave ~1.021x instructions, and the cycle ratio
only ~1.023x — still at the 1.02 line, not under it. The rest is the algebra: the
`operator+<slice_view, ...>`, `mitc_transform_b_` and `mitc4_covariant_strain...`
terms are the section-arithmetic hot paths, where the eager element-wise operators
do not get Eigen's expression fusion (previously Eigen hoisted `capacity()` and
`.data()` out of the loop and let `mitc4` see the operands). Recovering that means
expression templates, which is a layer in its own right, not a container swap.

**Measured end state on MYSTRAN** (alternating same-session A/B, non-overlapping);
NASTRAN and LAPACK are unaffected and sit at 0.993 and 0.998:

| | cycles:u ratio | instructions:u ratio |
| --- | --- | --- |
| before the zero-fill fix | 1.0855 | 1.0588 |
| after the zero-fill fix | 1.0519 | 1.0361 |
| after `__restrict` (current, = the accepted state) | **1.0506** | **1.0323** |

Wall-clock on the same deck, alternating same-session A/B: 47.85-48.04s
(Eigen) vs 50.21-50.34s, i.e. **1.047**. `__restrict` is the last change that
is a strict win on every corpus; everything past it was measured and either
reverted or not attempted.

Three independent findings, each with its own minimal reproduction:

1. **The matmul code is not wrong.** `cblas_dgemm` agrees with gfortran's
   `MATMUL` to 1.9e-16 on a reduced case; the portable ikj loop agrees
   exactly. The old `Eigen` path and both new ones are all acceptable
   arithmetic.
2. **It is FMA, not threading.** `OPENBLAS_NUM_THREADS=1/2/4` gives byte-identical
   output (so "the threaded build is nondeterministic" is FALSE — it was
   retracted). `OPENBLAS_CORETYPE=PRESCOTT` (SSE2, no FMA) → PASS;
   `HASWELL` (FMA) → FAIL. The golden comes from gfortran's `MATMUL` running
   scalar baseline x86-64 arithmetic; a fused multiply-add rounds once where
   the golden rounds twice, and an ill-conditioned deck amplifies that to ~5%.
   **A third cause remains**: `NAS S30 3 digit exponent 1` fails under every
   core type, so FMA does not explain all 23.
3. **A threaded BLAS is the wrong default here.** MYSTRAN calls BLAS from its
   own serial loops and ships `SET_BLAS_THREADS(1)` to cap the fan-out — but
   that routine is a **no-op** unless `MYSTRAN_USE_OPENBLAS` was defined at
   configure time, and MYSTRAN's own build links Reference-LAPACK. Its source
   comment states the contract: "the routine is a no-op" for any unrecognised
   provider, and warns that per-call thread fan-out "actually slows the solver
   down". Linking a threaded OpenBLAS next to it violates that contract, which
   is exactly the 6.8× above.

So MATMUL is correct and in-tree; what must not happen is putting a **foreign
BLAS** on a corpus's link line. The e2e suite's use of the vendored library is
for speed only and is what the `tests/perf/` ratios are measured against.

### Test System

- **CMake-based**: `tests/CMakeLists.txt` auto-globs `.f`/`.f90`
- **3 targets per test**: Fortran exe, f2c convert, C++ exe
- **Diff via CTest**: `scripts_v2/util/f2c_diff.py` compares stdout character-for-character
- **Fortran output cache**: `tests/cache/<name>_{FC}_{mode}.txt` (git-managed)
- **Multi-file tests**: subdirectories with own `CMakeLists.txt` + `f2c_convert.txt`
- **Gap tests**: `gap_*.f` are known-unsupported patterns — do not fix them
- **Blacklist**: `tests/blacklist.json` — never modify (user-controlled)

### NASTRAN-95 Integration

```
target_dir/
├── f2c_state.json      System state — NEVER manually edit (only edd_loop.py writes this)
├── curr/               Current mixed build
├── latest/             Last known-good (renamed from curr on PASS)
├── cpp_candidates/     alforce-generated .cpp/.h files
└── f2c_log/            Build logs per stem
```

### 🔁 EDD Three-Layer Pipeline

```
Error Production (edd-loop)  →  Gap Extraction (f2c-error-to-test)  →  TDD Fix (alforce-tdd)
(outer loop: 1-by-1             (bridge: isolate minimal test       (inner loop: fix src/ via TDD,
 replacement on real project,    case, produces tests/gap_*.f)        full regression)
 verified by build+benchmark,
 never modifies src/)
```

1. **`edd-loop` (Error Production)** (`edd_loop.py`) — production-driven incremental replacement; verifies each stem via build + benchmark. Never modifies `src/`.
2. **`f2c-error-to-test` (Gap Extraction)** — isolates a failing pattern into a minimal `tests/gap_*.f`. Commits the test case. Never modifies `src/`.
3. **`alforce-tdd` (TDD Fix)** (`tdd_loop.py`) — picks the first failing entry from `todo_v2.yml`, fixes `src/`, runs full regression, commits. Only modifies `src/`.

Each layer has its own skill definition in `.github/skills/`.

### NASTRAN Benchmark Criterion

The NASTRAN benchmark must always show `FAIL: 0`, with `TOTAL` equal to the
number of cases the plan discovers — 132 as measured, and NOT pinned as a
literal. Do not relax timeouts or accept TIMEOUT/DIFF as "good enough."

**Why the number moved off 129.** The acceptance moved from three per-corpus
Python scripts to a data-driven plan (`build_<corpus>/verification_plan.json`,
schema in `scripts_v2/verification_plan.py`, one mechanism in
`scripts_v2/edd/bench_suite.py`). The old scripts counted cases they could
form a run for; the plan discovers every case the corpus declares
(`verification/` minus `Archive` = 132) and REFUSES a case it cannot run
rather than skipping it. That is strictly more cases judged, not a relaxed
criterion — which is why the invariant is now `FAIL: 0` plus
`TOTAL == discovered`, and why pinning 129 would have hidden the recovery of
the 19 restart-chain members and the 3 cases that had been silently skipped.

### Efficiency Criterion — `all_pass` Is a Rolling Baseline

**The acceptance line is `current / all_pass <= 1.02`** (relaxed from `<= 1.0` on
2026-09-12, when global 64-byte function alignment was adopted; see below).

- `all_pass` is a **rolling tag**: it always points at the newest commit that passed
  the full gate. Only it is the comparison anchor — versions older than it are
  superseded and their numbers are irrelevant.
- **When any commit measures stably within the acceptance line, move the tag
  forward** (`git tag -f all_pass <rev>`). That is an obligation, not an option; the
  old anchor then drops out of the comparison set.
- "Stably" means alternating same-session A/B with **non-overlapping ranges**, not a
  single reading. Absolute seconds are never comparable across sessions.
- Confirm what the tag points at (`git rev-parse --short all_pass`) before using it.
  An archive **directory name** containing "all_pass" is not authoritative — one such
  directory held a revision 22 commits older than the real tag, which produced a
  wrong attribution.
- The pure-Fortran build is a **load reference**, never the acceptance line; the
  reference binary does not depend on `src/`, so its number is stable and is what the
  ratio's denominator is persisted from.

#### Global 64-byte function alignment is fixed build policy

Both the generated C++ and Fortran are compiled with `-falign-functions=64`
(the corpus config's `policy_flags`; `DEFAULT_MODE_FLAGS` in
`scripts_v2/edd/generic_builder.py` holds the default). This is **not optional**
and is not to be removed or made conditional.

Why: a hot function's speed depends on which 64-byte phase its code lands at.
Same machine code, same data, only the link address moved → instructions
**identical**, cycles **+31.5%**, `stalled-cycles-frontend` **17.7×**. Minimal
reproduction with address control: `tests/perf/repro_code_alignment/`.

This is a **generic** measure applied to the whole program. It must never be
narrowed to named files, named libraries, or named CMake targets: a transpiler
cannot know which files of a target project are performance-critical, and
special-casing them is forbidden. (A BLAS-target-scoped variant was implemented,
measured, and then removed for exactly this reason.)

Both sides get it, including the pure-Fortran reference — the reference is a
layout victim too (its `dgemv_` sat at mod 64 = 32). Aligning only one side
would improve the printed `curr/origin` ratio partly by leaving the other
unlucky.

Known, accepted residue: global alignment removes the layout regression but
does **not** beat the old anchor. Measured, aligning the C++ side only:
1.142 → 1.017 (48.691–49.510s vs the unaligned anchor 47.865–48.997s). Aligning
everything pushes some other function into a bad phase, so a purely
C++-side number still overstates the fix — see the like-for-like figure below.
That residue is why the line is 1.02, and it is reported as measured rather
than tuned away with special cases.

**The reference is a layout victim too, and by more than the C++ side.** Once
the reference is also aligned it measures ~12.6% faster (41.183s vs 47.147s on
round 1), so the aligned-vs-aligned ratio is **≈1.18**, not 1.017. The 1.017
figure compares aligned C++ against an *unlucky* reference and therefore
flatters the C++ side; anyone quoting a C++-vs-Fortran ratio must state whether
the reference was aligned, because the two differ by more than the regression
being chased.

Part of that ~1.18 is a genuine instruction-count difference, not layout: on a
BLAS-heavy deck the pure-Fortran build executes ~10% fewer instructions
(194.4G vs 214.3G). The two builds link the **same** netlib BLAS and call it
with the same data, so `dgemv_`/`dtrsv_` execute identical instruction counts —
the delta is **outside** BLAS, i.e. in the f2c-generated code and the C++
runtime. Alignment removes layout luck; it does not close a code-density gap.
The baseline for acceptance remains `all_pass` (measured as a C++-vs-C++ ratio),
never the Fortran reference.

### Bilingual Convention

- Python/C++ comments: English
- Problem descriptions / spec docs: Chinese
- Git commits: English (with `Co-Authored-By: Claude Code <noreply@anthropic.com>`)
- Test `.f`/`.f90` files: Fortran

### O1 Optimization Roadmap

[`ROADMAP.md`](ROADMAP.md) defines an O1 pipeline performing 11 "safe equivalent
transformations" at the AST level (no CFG construction). O1c must operate on the
pass pipeline — never bypass the existing lowering structure. Not yet implemented.

### Documentation Index

| File | Content |
|------|---------|
| [`README.md`](README.md) | Project overview, quick start, feature summary |
| [`ROADMAP.md`](ROADMAP.md) | O1 optimization pipeline plan |
| [`docs/architecture/README.md`](docs/architecture/README.md) | Pipeline, source tree, AST node reference, test system |
| [`docs/project/workflows.md`](docs/project/workflows.md) | TDD / EDD / find_bad_apples 三套流水线的伪代码 + 流程图 |
| [`docs/reference/codegen.md`](docs/reference/codegen.md) | Code generation conventions |
| [`docs/reference/compatibility.md`](docs/reference/compatibility.md) | ABI compatibility, compiler differences |
| [`docs/syntax/`](docs/syntax/) | Per-feature Fortran→C++ mapping documentation |
| [`docs/reference/pitfalls.md`](docs/reference/pitfalls.md) | Common pitfalls |
| [`docs/reference/scripts.md`](docs/reference/scripts.md) | Full usage & flags for every script |
| [`.github/skills/`](.github/skills/) | Skill definitions (EDD layers, code-review, convert, onboard-corpus, corpus-setup) |

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.
