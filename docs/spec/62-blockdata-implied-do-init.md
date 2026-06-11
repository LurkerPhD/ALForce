# BLOCK DATA ImpliedDo Initialization

## Problem

`test/data_double_from_double_and_float.f` contains a `BLOCK DATA` subprogram with a nested
implied-DO DATA statement:

```fortran
block data
common/misc/ skip(10,2)
double precision skip
data ((skip(i,j),i=1,10),j=1,2)/0.,3.,8*0.,1.d10,1.d10,2.,7*0./
end
```

The C++ code generator's BlockData handler iterated through DATA statement targets
and tried to extract `.get("name", "")` from each target.  ImpliedDo nodes have no
`name` field, so the initialization was silently skipped — the constructor body was
emitted empty, leaving the COMMON buffer zero-initialized.

Additionally, the dimension map (`bd_dim_map`) was only populated from type
declarations (e.g. `DOUBLE PRECISION`), which carry empty `dimension=[]`.  The
actual dimensions live in the `COMMON` declaration (`dimension=[[10], [2]]`) but
that was skipped because COMMON is in the exclusion list `("", "COMMON", "PARAMETER", "SAVE")`.
This caused the column-major index to collapse to just `(i-1)` instead of `(i-1)+(j-1)*10`.

## Fix — `deepf2c/codegen/generator.py`

Three changes:

1. **Collect COMMON dimensions into `bd_dim_map`** — added a new block inside the
   `for stmt in body:` loop (lines 887–894) that checks `vt == "COMMON"` and copies
   each variable's dimension list into `bd_dim_map` if not already present.

2. **Emit typed pointers for each COMMON variable** — before processing DATA
   statements, emit `f2c_double* _bd_p_skip = reinterpret_cast<f2c_double*>(misc_ + 0);`
   declarations so the initialization can write through a familiar pointer type.

3. **Handle ImpliedDo targets recursively** — new method `_emit_blockdata_ido()`
   always emits a for loop for the current ImpliedDo level.  If the body is another
   ImpliedDo (nested), it recurses; otherwise it emits the leaf assignment reading
   from a C++ value array (`_bd_v_skip[_bd_vi]`) and increments the counter.

4. **Helper method `_ido_innermost_name()`** — extracts the innermost variable name
   from a (possibly nested) ImpliedDo tree.

5. **Handle single-element dimension lists** — added `len(d) == 1` branch to the
   dimension-size extraction so `[10]` is parsed correctly as size 10.

## Files Changed

- `deepf2c/codegen/generator.py` — BlockData handler, new `_ido_innermost_name` and
  `_emit_blockdata_ido` methods

## Impact

- `[x] data_double_from_double_and_float` — now PASSes
