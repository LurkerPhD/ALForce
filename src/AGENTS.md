# AGENTS.md — the transpiler (`src/`)

Rules that bind changes to the compiler itself. Repo-wide guidelines are in
[`../AGENTS.md`](../AGENTS.md); everything here is additional.

## Layer boundaries — never cross them

```
dict AST ──[analysis]──→ HIR ──[lowering]──→ CppIR ──[emit]──→ C++ text
```

| Layer | May | Must NOT |
|---|---|---|
| `src/passes/` | analyze AST/HIR, populate `ctx.*`, orchestrate lowering | emit C++ syntax strings, build CppIR nodes directly |
| `src/lowering/` | translate HIR→CppIR node by node | do analysis (call graphs, type inference), optimize CppIR |
| `src/cpp_ir/` | represent and emit C++ semantics | contain Fortran knowledge, reference HIR nodes |

Imports go one way only: `passes` → `lowering` → `cpp_ir`/`abi`. Never the reverse.

Rationale, the single-authority rule, and the "why not recompute" worked example:
[`../docs/architecture/ir-layers.md`](../docs/architecture/ir-layers.md).

## Compiler invariants — never violate

Each must hold at every point in the pipeline. Violating one produces wrong
output that is hard to locate. Per-invariant rationale and what enforces it:
[`../docs/architecture/invariants.md`](../docs/architecture/invariants.md).

1. **Single source of truth.** After the AST→HIR bridge the raw AST is destroyed;
   never restore it. Never re-derive from HIR what the symbol table answers.
2. **ABI consistency.** Never change parameter passing, name mangling or type
   mapping outside `src/abi/` + `src/type_mapping.py`.
3. **Memory-layout consistency.** Never change COMMON layout or EQUIVALENCE
   anchor math without a gap test proving gfortran/ifort parity.
4. **Name resolution.** Every symbol maps to exactly one valid C++ identifier.
   Never hand-concatenate `f"{name}_"`; always route through `AbiTarget.mangle()`.
5. **Implicit typing determinism.** The first-letter rule, and nothing beyond it —
   never make implicit typing context-dependent.
6. **Side-effect visibility.** `SAVE`/static and by-reference state goes in static
   storage, never the stack. Never reorder calls that mutate shared memory.
7. **Source round-trip.** CppIR nodes carry the Fortran `SourceSpan`; diagnostics
   show Fortran locations, not generated C++ lines.
8. **Type & symbol consistency.** Every expression is typed before it is consumed;
   every referenced name resolves to exactly one symbol entry. Never add a silent
   default for an unresolved reference.

**Phase 1 gate:** `PassPipeline.purge_ast_after_n_passes = 8`. Only
`src/passes/ast_to_hir.py` may read `input_data`; any Phase 2+ reader gets `None`
and must fail. A regressed pass must fail loudly, never silently read stale data.

## Where the rest is documented

| You need | Read |
|---|---|
| `PassContext`, pass metadata, dependency checking, AST purge | [`../docs/architecture/pass-context.md`](../docs/architecture/pass-context.md) |
| The pass pipeline, phase by phase | [`../docs/architecture/pipeline.md`](../docs/architecture/pipeline.md) |
| Lexer, parser, HIR, lowering, cpp-ir, ABI, each pass | [`../docs/kernel/`](../docs/kernel/) |
| Runtime headers | [`../docs/reference/runtime-and-abi.md`](../docs/reference/runtime-and-abi.md) |
| Fortran syntax → C++ mappings | [`../docs/syntax/`](../docs/syntax/) |

## Scripts you run from this directory

```bash
# Convert one file — writes .cpp/.h into the output dir
pypy3 scripts_v2/run_pipeline.py <path>

# Step control: resume from a specific step instead of re-running all of them
pypy3 scripts_v2/run_pipeline.py <path> --from <step>
pypy3 scripts_v2/run_pipeline.py <path> --only parse      # parse, don't generate
pypy3 scripts_v2/run_pipeline.py <path> --int8            # 8-byte integer width
pypy3 scripts_v2/run_pipeline.py --status <workdir>

# Unit tests for the transpiler (never cached)
python3 -m pytest tests/unit -q
python3 -m pytest tests/unit/test_pass_dependencies.py -q   # ctx field declarations
python3 -m pytest tests/unit/test_layer_imports.py -q       # no circular layer deps
```

Anything that verifies a **conversion** result goes through
`python3 scripts_v2/test.py` — see [`../tests/AGENTS.md`](../tests/AGENTS.md).
Full flag reference: [`../docs/reference/scripts.md`](../docs/reference/scripts.md).

## Rules for any modification

1. **One Pass per file.** A file under `src/passes/` contains exactly one Pass
   class, and its single responsibility is stated in `pipeline_def.py`.
2. **`requires` / `produces` are complete.** Declare every ctx field the pass
   reads and writes — including in-place mutation (`ctx.X[k] = v`,
   `ctx.X.attr = v`). Enforced by `tests/unit/test_pass_dependencies.py`.
3. **No string-concatenated runtime names.** Every Fortran→C++ mapping lives in
   `src/intrinsics.py` (`FORTRAN_INTRINSIC_TO_C`). Never hardcode `f2c::xxx`.
4. **CppIR nodes, not raw strings.** Lowering emits typed nodes; C++ syntax
   decisions live in `src/cpp_ir/emitter.py` only.
5. **The emitter is stateless.** Every `emit_*` is a pure function.
6. **Validation is fatal.** `src/cpp_ir/validation.py` failures stop the
   pipeline; they are not warnings.
7. **No circular layer imports.** Enforced by
   `tests/unit/test_layer_imports.py` and `pyproject.toml [tool.importlinter]`.
8. **No sidecar collections.** The scoped symbol table (`ctx.global_symbols`)
   and the HIR are the only semantic authorities. Do not build name→attribute
   sidecars that re-derive what the symbol table already answers
   (`is_procedure`, `used_as_function`, `used_as_variable`). When several passes
   need one fact, put its single traversal in `src/hir/` and have every consumer
   import it — never re-implement the walk. Rationale and worked examples:
   [`../docs/architecture/ir-layers.md`](../docs/architecture/ir-layers.md) §4.
9. **The runtime namespace is `f2c`.** `namespace f2c { void cexp(...); }` — no
   redundant `f2c_` / `fortran_` prefixes inside it.
10. **No hardcoded special cases.** Generic logic only: never branch on a specific
    Fortran identifier, block name, or file path. `if x == 'zzzzzz'` and
    `if filename == 'foo.f'` are both forbidden — the transpiler must work for any
    input. If a pattern seems to need a special case, generalize the logic.
    *Exception:* gfortran-vs-ifort ABI differences are real external constraints,
    not special cases.

## Knowledge base — search before writing

`kb_rag` holds the Fortran standard, C++ Core Guidelines, the gfortran manual and
LLVM/compiler-architecture references. Before modifying `src/` on a task touching
Fortran syntax, types, intrinsics, I/O, ABI, type mapping, or compiler/IR/pass
architecture, **call `search_kb("刀盾", "<query>")` first**. Treat retrieved
chunks as the authority for the semantic layer; use `answer_question` for a
synthesis.

If `kb_rag` is unreachable, state "KB unavailable" **at that call site** — it is
not a one-time statement, and the next `src/` change needs it again.

## Fix at the root, not at the symptom

**Never fix generated C++ as the final answer.** A generated `.cpp` may be
edited only to test a hypothesis; the fix must be in `src/`. Generated code is
ephemeral — regenerating from the same source must reproduce the fix.

### Root cause = the semantic authority

A root-cause fix reads from the structure that **defines** the Fortran semantics
for that behavior, not from a proxy that merely agrees with the current failing
test. A proxy passes today and breaks on the next variant.

Before committing: enumerate every hypothesis that satisfies the failing test;
if more than one survives, add a test that separates them, or commit the one
derived from the semantic authority and name the others as proxies. If the
authority fix is larger than the proxy fix, that is not a reason to defer it.

The authority sits in whichever layer defines the behavior: source syntax in the
lexer/parser, declaration and type semantics in the HIR, Fortran→CppIR mapping
in lowering, C++ syntax in the emitter, C++ runtime semantics in the headers.
"At the root" means at that layer — not that every fix is an HIR fix.

Worked example: the `F2C_COMMON` member-order bug was fixed by reordering
bindings from the merged layout to the scope-insertion order. That was a proxy —
the authority is the unit's own COMMON statement. The next variant (type
declarations preceding the `COMMON`) failed again.

## TDD gate

Every `src/` change starts from a committed failing case. The full procedure,
and the requirements the case itself must meet, are in
[`../tests/AGENTS.md`](../tests/AGENTS.md).

## Runtime codegen constraints

`src/runtime/` is `#include`d by every generated translation unit, so its four
constraints bind all output — they are stated, with their measurements, in
[`runtime/AGENTS.md`](runtime/AGENTS.md): `-fno-strict-aliasing` and `__restrict`,
the custom allocator's lost bulk-init path, storage that must not move on shrink,
and the ban on a foreign BLAS.

## O1 roadmap

[`../ROADMAP.md`](../ROADMAP.md): 11 safe AST-level transformations, no CFG. O1c
must operate on the pass pipeline — never bypass the existing lowering.
Not yet implemented.

## Report what is true, not what pleases

The root [`AGENTS.md`](../AGENTS.md) §3 states this in full. Here it decides
whether a fix claim is honest:

- **Never open with agreement, and never soften a finding** to match what the
  reader appears to want — including when the finding is that the reader's own
  instruction or design is what is wrong.
- A working directory artifact is not evidence. `gen/<stem>/<stem>.cpp` exists
  whether or not the current `src/` produces it (`flow/convert.py` keeps the
  mtime of unchanged bytes, and fails the edge without writing a verdict when a
  conversion produces no C++). Ask `ninja -n` or look for the verdict; never
  `stat`.
- A later measurement beats an earlier statement: retract the old one out loud,
  in the same turn.
