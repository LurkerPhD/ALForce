# Code Review Findings — audit-remediation series (2026-08-18)

Independent review of the 15 commits in `688c089f..b947615a` (handed off in
`docs/review_handoff.md`).

## Verification reproduced (all independently confirmed)

```
$ python3 scripts_v2/test.py run
  1139 PASS / 0 FAIL / 0 DIFF  (EXIT=0)   # 4 compilers × i4/i8, 1168 stems
$ python3 -m pytest tests/unit -q -p no:cacheprovider --no-cov
  786 passed
$ python3 scripts_v2/util/check_pass_metadata.py
  PASS: produces declarations consistent with ctx writes in all 43 pass files
$ python3 scripts_v2/util/check_determinism.py --single tests/e2e_single/2int.f
  PASS: output identical across seeds (0, 1, 2)
```

Working tree clean at review time. The author's evidence claims in the
handoff hold exactly.

## Findings (severity-ordered)

### 1. [Medium] `_promote` deviates from F2018 10.1.5 for complex+real with a wider real kind

`src/passes/expr_type_resolution.py:78` `_promote` decides rank first
(complex>real>integer) and only consults kind width *within* a rank. For
`complex(4) + real(8)` it returns `complex4`, but the standard's result-kind
rule (F2018 10.1.5) is precision/range-driven across the complex-real
boundary: gfortran gives **kind 8** (verified empirically — `KIND(C4+R8)`
prints 8). The existing unit test `test_complex_beats_real` only covers the
equal-width `complex8 + real4` case and cannot distinguish the two rules.

- **Current codegen impact: none.** `HirBinaryOp.cpp_type` is not consumed by
  lowering: `_hir_expr_cpp_type` recurses into the operands, and only
  `is_integer_cpp_type` feeds the wrap-around decision.
- **Latent:** any future consumer that reads a binary op's semantic type for
  emission-form decisions inherits the wrong kind.
- **Fix at the authority:** correct the promotion rule; add the
  distinguishing test `complex(4) + real(8) → kind 8` first.

### 2. [Low] H007 gate does not cover nested (≥2-level) CONTAINS subprograms

`src/hir/validation.py:48-57` — the recursion
`validate_hir_units([child], check_expr_types=..., unit_params=...)` drops
`symbols`/`external_module_use`, so H007 name-resolution runs only for
top-level units and their **direct** children. Grandchildren (internal
subprograms of internal subprograms) still get H008 expression-type checks
but not H007 name checks.

Not a real gate hole today — an unresolved name still leaves `cpp_type=None`
and H008 flags the variable/call node — but it is a defense-in-depth gap and
the recursion is easy to misread.

### 3. [Low] step6 gate hardening over-blocks partial conversion

`src/steps/step6_transpile.py:282-292` — a single H007/H008 error in *any*
unit marks **every** source file failed (`.cpp` suppressed, header-only).
Deliberate ("never emit a buildable-but-wrong .cpp"), but it overrides the
per-file independence that `fail_fast=False` guarantees for every other error
code. In a large batch, one file with a gate gap discards all other files'
output. Works for the single-stem EDD flow; consider scoping the hard-fail to
the affected units/files.

### 4. [Low] Dead-but-silently-wrong `f2c_real` default for external PARAMETERs

`src/passes/expr_type_resolution.py:254-256` — the
`info.get("is_parameter") → f2c_real` branch is unreachable: both
`external_module_use` record sites filter `cpp_type is None or is_void_cpp_type`
(`module_use_pass.py:495`, `:871`), so `cpp_type` is always present (the
handoff's claim (b) is confirmed). If that invariant ever relaxes, an INTEGER
PARAMETER silently types as `f2c_real`. Dead-branch landmine; consider making
it loud.

## Confirmations of the handoff's focus items (no issue found)

- **`_parse_star_length` tuple change** (`863b2997`): single caller
  (`_parse_character_length`, `parser.py:2345`), all consumers updated;
  unresolved symbols carry `length_name` forward and degrade via
  `CharLenResolutionPass._degrade_assumed`, preserving the assumed-length ABI.
- **`_collect_stmt_var_names`**: CppIR statement/expression nodes have no
  dict/tuple fields, so the dataclass walk (list + field recursion) covers all
  nested nodes; the structured walk is strictly more precise than the old
  render-then-substring scan.
- **`abi_fwd_decl_name` / forward-decl tuples**: dedup semantics preserved
  exactly (module/BIND(C) procedures still excluded from `seen_fwd_names`);
  the `call_hir` external/dummy merge is behavior-identical (both branches had
  identical bodies).
- **Descriptor predicates** (`67fc30d1`): all 8 consumption sites call the
  predicates; `unit_hir.py:70` assumed-shape hidden-dim ABI untouched.
- **H007 restore bug** (`b947615a`): `_lookup_in_hosts` restores the current
  unit in `finally` — fixed as claimed.
- **H008 exemption cascade** (`9fb1dbd1`): exempts only the *operation* node;
  operands are still individually checked, so an untyped variable is always
  flagged. It does leave e.g. `size(a)+1` untyped (type is inferable) — a
  minor weakening, not a hole.
- **step6 hardening** (`b947615a`): behaves exactly as documented; only the
  whole-batch scope (finding 3) is noteworthy.
- **`--dump-ir`** (`63f361d2`): tree structure fully serialized; leaf values
  (CppType / SourceSpan / Enum) fall back to `repr` — lossy for those leaves,
  acceptable for a debug tool but not a lossless IR dump.
- **All 10 HirExpr subclasses** dispatched in `_lower_expr_impl`; the loud
  `PipelineError` fallback is unreachable by construction of the gate.
- **`HirCallArg` ABI preservation** (`2602e7c7`): `_make_range_replacer`
  rebuilds `HirCallArg` with all three fields (`expr`, `arg_abi`, `char_len`)
  and still recurses into `a.expr`.
- **COMMON variable-list merge** (`a48760f1`): name-merging logic preserved in
  the shared path; COMMON layout byte-identical (0 DIFF).

## Pre-existing (not introduced by the series, flagged per AGENTS.md)

- `src/passes/hir_validation.py` hosts two Pass classes
  (`HIRValidationPass` + `HIRPreLoweringValidationPass`) — violates the
  one-pass-per-file rule; predates the series (since `0f39c080`).

## Bottom line

The series is sound: every claimed fix reads from its semantic authority, the
H007/H008 gates are effective, and all verification evidence reproduces
exactly. Findings 1 and 2 are worth addressing before the semantic-type field
gets wider lowering consumption.

## Findings disposition (2026-08-18, commit `1a234575`)

All four findings were addressed and the full regression re-verified
**1139 PASS / 0 FAIL / 0 DIFF** (unit 790 passed, metadata/determinism PASS):

1. **`_promote` complex+real kind** — corrected to return the REAL operand's
   kind (gfortran empirical `KIND(C4+R8)=8`); distinguishing tests added.
2. **Nested CONTAINS H007 chain** — `validate_hir_units` now threads a full
   host chain through recursion; grandchild host references resolve, and each
   unit is checked exactly once.
3. **step6 over-blocking** — H007/H008 diagnostics now carry their unit's
   `source_file`, and only the affected files fail (per-file independence
   preserved for the rest of the batch).
4. **Dead `f2c_real` external-PARAMETER branch** — made loud (returns None so
   H008 fails loudly if the `cpp_type`-always-present invariant ever relaxes).

Pre-existing item (one-pass-per-file for `hir_validation.py`) predates the
series (since `0f39c080`); left untouched per AGENTS.md §3, noted for a
future cleanup.
