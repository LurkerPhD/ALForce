# AGENTS.md — Behavioral Guidelines + DeepF2C Reference

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## 0. LLVM Pass Architecture — Design First

DeepF2C follows a **standard LLVM-style Pass pipeline**. All modifications must respect this architecture.

### Pass Pipeline

```
Fortran .f → Lex → Parse → parse.json (dict AST)
    → [33 Passes] → C++ .cpp/.h
       ├─ Phase 1: AST → typed HIR     (6 analysis passes)
       ├─ Phase 2: Cross-unit analysis (11 analysis passes)
       ├─ Phase 3: Flow & ABI          (4 analysis passes)
       ├─ Phase 4: Storage & Lowering   (4 transform passes)
       ├─ Phase 5: Post-lowering fixups (2 transform passes)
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

| Layer | Can | Must NOT |
|-------|-----|----------|
| `src/passes/` | Analyze AST/HIR, populate `ctx.*`, orchestrate lowering | Emit C++ syntax strings, build CppIR nodes directly |
| `src/lowering/` | Translate HIR→CppIR node-by-node (one Fortran construct → one CppIR construct) | Do analysis (call graph, type inference), do CppIR-level optimization |
| `src/cpp_ir/` | Represent C++ semantics (nodes, types, expressions), emit to text, analyze CppIR trees | Contain Fortran knowledge, reference HIR nodes |

### Rules for Any Modification

1. **Single-responsibility Pass**: Each file under `src/passes/` contains exactly ONE Pass class. No exceptions.
2. **No string-concatenated runtime names**: All Fortran→C++ function mappings live in `src/intrinsics.py` (`FORTRAN_INTRINSIC_TO_C`). Lowering and emitter reference this table — never hardcode `f2c::xxx` strings.
3. **CppIR nodes, not raw strings**: Lowering produces typed CppIR nodes (e.g. `CppWriteStmt`, `CppBinaryOp`). C++ syntax decisions live in `src/cpp_ir/emitter.py` only.
4. **Emitter is stateless**: Every `emit_*` function is a pure function. No mutable state shared between calls.
5. **Validation between stages**: `src/cpp_ir/validation.py` checks labels, types, and names. Validation errors are fatal (not warnings) — invalid IR stops the pipeline.
6. **No circular layer dependencies**: Lowering imports from `cpp_ir` and `abi`, never the reverse. Passes import from `lowering` and `cpp_ir`, never the reverse.
7. **Runtime naming convention**: `namespace f2c { void cexp(...); }` — no redundant `f2c_` or `fortran_` prefixes in the `f2c` namespace.
8. **Single source of truth — no extra collections**: The **only** semantic authorities are the scoped symbol table (`ctx.global_symbols`, name→attribute, per-unit scope) and the HIR itself. It is **forbidden** to build extra collections (project-wide unit-name sets, per-unit call-target sets, shadowed-variable sets, `_collect_*_var_names` re-scans, ...) that re-derive what the symbol table already answers — e.g. "is this name a procedure anywhere?" (`is_procedure`), "how is this name used in this unit?" (`used_as_function` / `used_as_variable` on the unit-scope symbol). Lowering must read these from the symbol table, never recompute them from the HIR. Deriving a name→attribute answer via a sidecar set is a scope-pollution patch by another name. (Exceptions: genuinely relational/cross-unit structures — call graph, EQUIVALENCE groups, COMMON layout, module-use maps — belong in `ctx.*` as dedicated pass-produced authoritative structures, not in the symbol table.)

### Analysis vs Transform vs Emit

| Pass type | Reads | Writes | Example |
|-----------|-------|--------|---------|
| **Analysis** | AST/HIR + `ctx.*` | `ctx.<field>` | `SymbolCollectorPass`, `FlowAnalysisPass` |
| **Transform** | HIR + `ctx.*` | CppIR nodes in `ctx._cpp_units` | `LowerToCppIRPass` |
| **Emit** | CppIR nodes | `.cpp`/`.h` text in `ctx._emitted` | `EmitPass` |

### Pass Metadata (`requires` / `produces`)

**`produces` semantics (LLVM-style):** A pass must declare in `produces` every ctx field
it writes — whether by assignment (`ctx.X = ...`) OR by in-place mutation
(`ctx.X[key] = val`, `ctx.X.attr = val`).  In-place mutation IS writing.

**Phase 1 invariant:** After the AST→HIR bridge (`FortranASTToHIRPass`), the raw dict AST
is destroyed via `PassPipeline.purge_ast_after_n_passes=8`.  Any Phase 2+ pass that reads
`input_data` gets `None` and must fail.  The only pass permitted to access the raw AST
is `ast_to_hir.py`.  Enforcement: `test_only_ast_to_hir_reads_input_data()` in
`tests/unit/test_pass_diagnostics.py`.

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

**Never fix generated C++ directly. DeepF2C is the only correct fix point.**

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

### Never Assume Generated Code Is Stale

**Check timestamps before claiming code is outdated.** The pipeline (`scripts_v2/run_pipeline.py`) and edd loop (`scripts_v2/edd_loop.py`) regenerate `.cpp`/`.h` files into `cpp_candidates/` whenever `src/` changes. If `cpp_candidates/<stem>.cpp` is **newer** than all files in `src/`, the generated code is current — do NOT suggest re-running the pipeline.

| Check | Command |
|-------|---------|
| Is generated code stale? | `test cpp_candidates/mis/bound.cpp -nt src/passes/pipeline_def.py && echo current \|\| echo stale` |
| When was cpp_candidates last built? | `ls -lt build_nastran/cpp_candidates/_pipeline_done` |

If `_pipeline_done` exists and is newer than `src/`, the pipeline output is synced. If `edd_loop.py` triggered a rebuild (you'll see "deepf2c .py modified → purging cpp_candidates" in its output), it already handled the update.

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
- NASTRAN benchmark must always show `PASS: 129, FAIL: 0` — no exceptions.
- If a constraint seems overly strict, ask the author rather than assuming it can be relaxed.

## 10. TDD-Driven: No Change Without a Failing Test Case

**All deepf2c modifications must originate from actual runtime errors encountered in real use. Every fix starts with a minimal, committed test case.**

Before modifying ANY file under `src/`:

1. **Find the failure in actual use** — a build error, runtime crash, or DIFF from a real project (e.g., NASTRAN-95 incremental conversion).
2. **Isolate a minimal test case** under `tests/` that meets ALL of:
   - ✅ Fortran version builds and runs correctly with gfortran/ifort, exits without error
   - ✅ Uses stdout/screen output to demonstrate whether the functionality is correct
   - ✅ Current deepf2c fails on conversion, build, run, or DIFF for this case
   - ✅ The test can be a single `.f` file or a multi-file directory, as needed
3. **Commit the failing test case alone** — `git add tests/<name>.* && git commit -m "gap: <description>"`
4. **Only then modify `src/`** — changes must be limited to making the newly-added test PASS. Before committing the fix, run the semantic-authority check in §5: the fix must read from the structure that defines the behavior, not a proxy that merely agrees with the test. Never directly modify the external project files (NASTRAN-95, etc.) that triggered the discovery.
5. **Full regression** — `python3 scripts_v2/test.py run` must show 0 FAIL, 0 new DIFF.
6. **Commit the fix separately** from the test case.

**deepf2c development and external project engineering are decoupled.** The transpiler improves through isolated, reproducible test cases — not by patching generated code or tweaking external project sources.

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

| Layer | Doc | Content |
|-------|-----|---------|
| **Top** | [`docs/architecture.md`](docs/architecture.md) | Pipeline, source tree, test system |
| | [`docs/compatibility.md`](docs/compatibility.md) | ABI, compiler differences, type system |
| **Mid** | [`docs/codegen.md`](docs/codegen.md) | Code generation conventions |
| **Bottom** | [`docs/syntax/`](docs/syntax/) | Fortran syntax → C++ mappings (grouped by feature) |
| **Project** | [`docs/project/`](docs/project/) | NASTRAN-95 build, edd loop workflow |
| **Ref** | [`docs/reference/`](docs/reference/) | Quick reference, common pitfalls |
| **Skills** | `.github/skills/` | Skill breakdown for each EDD layer |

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

| Point | Invariant | Enforcement |
|-------|-----------|-------------|
| Loop start | No uncommitted changes in `tests/`, `src/`, or elsewhere | `_git_status_all()` check, abort if dirty |
| After error-to-test | Agent must not modify `src/`, NASTRAN source, `build_nastran/`, or existing `tests/` files | `_git_status_all()` → Verify A block (rollback + retry) |
| Invalid test cleanup | All `gap_{stem}*` files removed on verify fail | Glob cleanup in retry loop + after exhaustion |
| Gap commit | Only `tests/gap_{stem}*` files are committed | `git add` scoped to gap paths |
| After tdd | `tests/` must be unchanged (tdd only touches `src/`) | `_git_status_all()` check, rollback if dirty |
| Fix commit | Only `src/` changes are committed | `git add` scoped to `src/` paths |
| Reconvert | Triggered automatically when `src/` content changes | `_snapshot_src_files()` mtime diff |

### One commit, one layer

A single commit must never mix test cases and src/ fixes:
- `gap: <stem> — <reason>` — only `tests/gap_{stem}*` files
- `fix: <stem> — <reason>` — only `src/` files

### No shortcut

Bypassing this sequence produces untested, non-general fixes.

### Templates in `config.json`

`config.json` encodes the EDD flow:

| Key | Used by | Purpose |
|-----|---------|---------|
| `prompt.error_to_test` | `edd_loop.py --fix` (Phase 1) | Agent-only: investigate prod failure, produce minimal test case, commit |
| `prompt.error_to_test_baseline` | `edd_loop.py --fix` (Phase 1, baseline) | Agent-only: triage mixed-build failure with no attributable stem → locate culprit → produce test case |
| `prompt.tdd` | `scripts_v2/tdd_loop.py` / `deepf2c-tdd` | Inner loop TDD: run regression, fix src/, commit |
| `agent` | `agent_runner.py` | Agent profile array: `[{"name": "...", "args": [...]}, ...]`. `args` is the full command (first element = executable, `{prompt}` placeholder) |

The `error_to_test` template is used in the first phase of the `--fix` pipeline.
It is narrowly scoped to error-to-test extraction only — no `src/` changes, no TDD.
The `nastran` key has been removed (previously used by the old monolithic prompt).

Agent selection is configured once in `config.json["agent"]` — a list of named profiles (`opencode1`, `opencode2`, ...), each with a full command line in `args` (`{prompt}` is substituted by `agent_runner.py`). Scripts take an optional `--agent <profile>` flag; when omitted, the first profile is used.

## 🛠 Script Reference — DO NOT REIMPLEMENT

**Never write ad-hoc build/run scripts.** Use these existing tools; they handle edge cases, flag combinations, and error recovery correctly.
**Testing rule (hard):** Never write a self-made script to run tests (batch convert/compile/diff loops are forbidden). All test verification — single test or subset — MUST go through `python3 scripts_v2/test.py` (use `--filter` / positional names / `--fc` / `-i` to scope it). Manual compile-and-run of generated code is allowed only as an intermediate diagnostic, never as the regression gate.

### `scripts_v2/test.py` — Regression test suite

**Purpose:** Build Fortran + run deepf2c pipeline + build C++ + compare outputs via CTest.  
**Usage:** `python3 scripts_v2/test.py list|run|update|report [options]`
| Subcommand | Effect |
|------|--------|
| `list` | List discovered tests |
| `run [names...]` | Run selected tests (default: all) and save results |
| `update` | Run all configs and reconcile `todo_v2.yml` |
| `report` | Summarize saved results |
| `run --fc gfortran` | Filter by Fortran compiler (default: both ifort+gfortran) |
| `run -i 4` / `run -i 8` | Filter by integer size (default: both i4+i8) |
| `run --filter STR` | Only tests whose name contains STR |
| `run -j N` | Parallel jobs (default: 16) |
| `run --kind KIND` | Only run tests of one kind |
| `run -v` | Verbose output |
**Important:** `BLACKLIST` → do **NOT** touch. Results are saved in `tests/cache/results/`.


### `scripts_v2/tdd_loop.py` — Iterative test-driven repair loop

**Purpose:** Read `todo_v2.yml`, invoke the agent (profile from `config.json["agent"]` or `--agent`) to fix each item, run full regression via `scripts_v2/test.py run`, commit fix.
**Usage:** `python3 scripts_v2/tdd_loop.py [--agent PROFILE] [--entry ID] [--max-iterations N] [-j N]`
| Flag | Effect |
|------|--------|
| `--agent` | Agent profile name from `config.json["agent"]` (default: first profile) |
| `--entry ID` | Focus on one open entry |
| `--commit ID` | Manually record a verified commit |
| `--reopen ID` | Reopen a skipped entry |
| `--max-iterations N` | Global entry limit (default 100) |
| `-j N` | Parallel build jobs (default 16) |
**Flow:** Read `todo_v2.yml` → call agent to fix → run `python3 scripts_v2/test.py run` (all 4 configs) → commit src/ on PASS → repeat until empty.

### `scripts_v2/util/agent_runner.py` — Unified agent interface

**Purpose:** Build and run the agent command from `config.json["agent"]` profiles. Each profile's `args` is the full command (first element = executable, `{prompt}` = prompt text, `{continue}` = `--continue` when resuming a session). Used internally by `scripts_v2/tdd_loop.py`, `scripts_v2/edd_loop.py`, and `scripts_v2/test.py`.
**Usage (as library):** `from agent_runner import run_agent; run_agent(prompt)` — profile from `config.json`; `run_agent(prompt, agent="opencode2")` selects a profile.
**Also callable directly:** `python3 scripts_v2/util/agent_runner.py "prompt" [--agent opencode1]`

### `src/pipeline.py` — deepf2c transpiler pipeline

**Purpose:** Convert Fortran `.f` → C++ `.cpp`/`.h` through 9 pipeline stages.  
**Usage:** `python3 scripts_v2/run_pipeline.py <paths...> [options]`
| Flag | Effect |
|------|--------|
| `--config JSON` | Project config with `source_dirs`, `target_dir` |
| `--single FILE` | Single file mode (parent dir = project root) |
| `--int8` / `--real8` / `--fno-automatic` | Fortran flags |
| `--step S` / `--from-step S` / `--to-step S` | Run subset of stages |
| `--force / -f` | Re-run even if step already done |
| `--status` | Show current pipeline progress |
| `--clean` | Clean intermediate files |
**Pipeline stages:** discover → survey → preproc → parse → fallback → analyze → transform → generate → package  
**Generated C++ goes to:** `.f2c_output/` (or `--output-dir`).

### `scripts_v2/build_nastran_manual.sh` — Pure-Fortran NASTRAN build (bash)

**Purpose:** Build NASTRAN-95 from pure Fortran sources using explicit gfortran commands.  
**Usage:** `./scripts_v2/build_nastran_manual.sh [-r] [-c] [-b DIR]`
| Flag | Effect |
|------|--------|
| `-r / --release` | `-O2` build |
| `-c / --clean` | Remove build dir before starting |
| `-b / --build-dir DIR` | Output path (default: `build_nastran/manual_build`) |
**Output:** `<build_dir>/bin/nastran`  
**Flags:** `gfortran -g -w -fno-range-check -fno-automatic -fcray-pointer -fallow-argument-mismatch -fallow-invalid-boz` (debug) / add `-O2 ...` (release).

### `build_nastran95.py` — Fortran & mixed Fortran/C++ build (Python)

**Path:** `.github/skills/nastran95-build/scripts/build_nastran95.py`  
**Purpose:** Unified build — pure Fortran or mixed (reads `f2c_state.json`). Called by `edd_loop.py` via `import build_nastran95`.  
**Usage:** `python3 build_nastran95.py [-b DIR] [-j N] [--clean] [--mode debug|release] [--f2c-state PATH]`
| Key function | What it does |
|-------------|--------------|
| `_build_mixed(build_dir, f2c_state, jobs, fflags, cxxflags, clean, incremental, cpp_candidates_dir)` | Copies `.cpp`/`.h` for PASS+WIP stems, removes for others; regenerates Makefiles; builds native `bin/nastran`. |
| `_build_fort(build_dir, ...)` | Pure Fortran build. |
**Critical detail:** Always DELETES all `.cpp`/`.h` in `curr/mis|mds|bd/` first, then copies from `cpp_candidates/` for PASS+WIP only. So the build dir is always in sync with `f2c_state.json`.

### `benchmark.py` — NASTRAN Verification Benchmark

**Path:** `.github/skills/nastran95-benchmark/scripts/benchmark.py`  
**Purpose:** Run NASTRAN test cases, compare output vs baseline with fuzzy numerical matching.  
**Usage:** `python3 .github/skills/nastran95-benchmark/scripts/benchmark.py -x NASTRAN_EXE [-t TEST] [--timeout N] [--max-test-time N]`
| Flag | Effect |
|------|--------|
| `-x / --nastran-exe PATH` | Path to the NASTRAN binary (required) |
| `--test / -t PAT` | Test name or glob |
| `--timeout N` | Per-test timeout (default: 300) |
| `--max-test-time N` | Auto-fail after N wall-clock seconds |
| `--verbose / -v` | Show detailed diff |
| `--keep-temps` | Don't clean working directories |
**Architecture:**
- `find_tests(pattern)` → discovers tests from `verification/<name>/` subdirectories
- `run_nastran(inp_file, nastran_exe, work_dir, timeout)` → runs NASTRAN, returns `{ok, elapsed, reason, stderr, outputs}`
- `_compare_outputs(gen_text, base_text, rtol)` → tokenizes, normalizes floats, compares
- **BLACKLIST** → do NOT touch. User controls it.
- **Scratch** → `benchmarks/NASTRAN-95/scratch/`; cleaned before each test.
- **Restart chains** → `TEST_DEPENDENCIES` dict for tests needing prior `.sof1` files.
- Baseline `.out` files live in `verification/<name>/<stem>.out`.

### `edd_loop.py` — Production-Driven Incremental Replacement Engine

**Path:** `scripts_v2/edd_loop.py`
**Purpose:** A project-level automation tool driven by **real production codebases** (e.g. NASTRAN-95). Calls deepf2c externally to incrementally replace Fortran sources in a target project with their C++ translations, one file at a time. Each replacement is verified via build + benchmark before advancing. Primary action: `prod` (1-by-1 incremental replacement). The initial bulk `f2c` conversion is handled by the `convert` skill.
**Usage:** `python3 scripts_v2/edd_loop.py -c cfg.json [--resume] [--fix] [flags]`
| Flag | Effect |
|------|--------|
| `--config / -c JSON` | Project config (required) |
| `--action / -a f2c\|prod` | Pipeline action(s) |
| `--reset` | Reset ALL stems to TODO |
| `--resume` | Resume from saved state |
| `--retry` | Reset non-PASS to TODO → resume. Implies `--resume`. |
| `--fresh` | Wipe target dir clean |
| `--keep-going / -k` | Continue after failures |
| `--fix` | Auto-fix failures on FAIL/DIFF/TIMEOUT via agent |
| `--agent` | Agent profile name from `config.json["agent"]` (default: first profile) |
| `--incremental / -i` | Preserve `.o` files |
| `--strategy clean\|overwrite\|rotate` | Build strategy (default: overwrite) |
| `--jobs / -j N` | Parallel jobs |
**EDD loop flow:**
1. Read `f2c_state.json` from target dir
2. Build baseline (current PASS stems as C++, rest as Fortran) + benchmark
3. If baseline FAIL → abort
4. Pick next TODO stem → deepf2c → build → benchmark
5. If PASS → update state; if FAIL → mark as BUILD_FAIL/DIFF/TIMEOUT etc.
6. Repeat until all stems processed
**Critical:** `f2c_state.json` is the SYSTEM STATE — do NOT manually edit. `edd_loop.py` is the only valid updater.

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.
