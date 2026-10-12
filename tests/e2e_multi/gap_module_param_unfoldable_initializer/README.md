# gap_module_param_unfoldable_initializer — un-foldable MODULE PARAMETER

## Symptom (baseline sweep round 12, BUILD_FAIL)

`build_jsonfortran/f2c_log/baseline.log` (59 stems all-C++, HEAD `2f492f40`)
fails to compile 4 TUs / 107 errors. The family that owns 11 of them is:

```
src/json_value_module.cpp:3911:16: error: ‘max_numeric_str_len’ was not declared in this scope
                                                      ; did you mean ‘_p_max_str_len’?
src/json_value_module.cpp:300:41: error: ‘real_exponent_digits’ was not declared in this scope
test/jf_test_02.cpp:313:81: error: ‘_f2c_retbuf_ucs4_join_default’ was not declared in this scope
                                    ; did you mean ‘_f2c_retbuf_ucs4_join_default_0’?
```

The generated module header exports nothing for the name, and the module's own
`.cpp` emits a **value-less** definition:

```cpp
// mod.cpp
f2c_i4 F2C_ABI_MODULE(unfoldable_params, real_exponent_digits) = {};
f2c_i4 F2C_ABI_MODULE(unfoldable_params, max_numeric_str_len)  = {};
// mod.h   — only the runtime includes; neither name is declared
```

## Root cause (semantic authority)

A named constant has **no link symbol** in C++, so a consumer's reference must be
satisfied by **inlining the folded value** at the use site. The folded value comes
from constant folding of the initializer (`src/param_expr.py::resolve_hir_param_expr`).
When the fold returns `None`, the module-constant emission path has **no
"render the un-folded expression" fallback**: it still emits an object definition,
but with an empty initializer (`= {}`), and does not put the name in the header.

The **procedure-unit**-scope twin of the same expression is fine — a unit-scope
constant falls back to emitting the un-folded expression as its `static`
initializer (measured with alforce):

```cpp
// the same expression written inside the procedure body
static f2c_i4 lred = f2c::floor<f2c_i4>(1.0f + std::log10(f2c::real(f2c::max_int(128, f2c::abs(-125)))));
static f2c_i4 lmax = lred + 6;
```

## Discriminating axis

**MODULE scope** + **initializer fails to fold**. Both are required:

| declaration site | initializer | alforce emits | result |
|---|---|---|---|
| module | pure value arithmetic (`rp*precision(1.0) + 2`) | `constexpr f2c_i4 real_precision = 17;` | OK |
| module | un-foldable call (`floor(1.0 + log10(real(...)))`) | `f2c_i4 F2C_ABI_MODULE(..., real_exponent_digits) = {};` + no export | **FAIL** |
| procedure unit | un-foldable call | `static f2c_i4 lred = f2c::floor<f2c_i4>(…)` | OK |

`log10(real(...))` is the corpus's real first un-foldable call: a real
transcendental is in none of `_MODEL_BY_TYPE` / `_VALUE_OF_FIRST_ARG` /
`_VALUE_OF_ALL_ARGS`. `max_numeric_str_len` has **no call at all** in its own
initializer — it only fails because its *operand* fails. A fix must therefore
cover the **chain**, not just the "top-level is a call" shape.

Note the `= {}` definition is not only a compile error for the consumer: it is a
**silently wrong value** (0). A fix that merely exports the name while leaving the
value empty still fails this case's output self-check.

## Why multi-file

The constant must come from an external module in its own translation unit; a
same-file module constant is handled by the local path and does not reproduce.

## Reference source

`benchmark/016-json-fortran/json-fortran/src/json_parameters.F90:110–120` and its
consumers `json_value_module.F90` / `json_string_utilities.F90` (`use json_parameters`).

## Test simplifications

The names/expressions are kept verbatim from `json_parameters.F90` (so the true
init chain is exercised), but the consumer is reduced to an external subroutine
whose driver is Fortran — the header/link scaffolding is irrelevant to the defect,
which is decided entirely at conversion time.

## Fortran / alforce

* Fortran: PASS on all four suite configurations; prints `PASS`, `error_cnt=0`.
* alforce: FAIL — BUILD_FAIL (`'real_exponent_digits'` / `'max_numeric_str_len'`
  were not declared in this scope).
