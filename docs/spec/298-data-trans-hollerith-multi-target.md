# fix: data_trans — Hollerith multi-target DATA initialization

## 问题描述

`data_trans.f` uses Hollerith constants (`4HDGTc`, `4H****`, etc.) in DATA statements with mixed array and scalar targets sharing a single value list. The generated C++ produced incorrect output for both scalar and array variables due to two bugs:

1. **Multi-target value distribution**: When a DATA statement has multiple targets with one value list (e.g., `DATA a, b /v1, v2, v3/` where `a` is an array), the code gave 1 value per target and appended remaining values to the last target, ignoring array dimensions.

2. **HOLLERITH array initializer priority**: In `_emit_declaration`, the check for a single HOLLERITH value was evaluated BEFORE the check for multiple array values, causing HOLLERITH arrays to only initialize with the first value.

**Fortran source excerpt:**
```fortran
Integer str_array3(2), str6
Data  str_array3, str6 /4Hbl12, 4H==@@, 4H++++/
```

**Expected output (ifort):**
```
   707406378
   1145258561
   1734767205
   1714500147
   1633969014
   1546791985
    724249387
   1061109567
  1666467652  1769236332
  1818780471  1750362416
   842099810  1077951805
  2105228154   775645294
```

**Before fix (C++ output):**
```
   707406378
   1145258561
   1734767205
   1714500147
   1633969014
   1750362416  (wrong — was "0iTh" instead of "1,2\")
   1077951805  (wrong — was "==@@" instead of "++++")
   ...
  1666467652  1666467652  (both elements same!)
  1818780471  1818780471  (both elements same!)
```

## 修改方案

### 1. Added `_get_body_dim_map` helper (generator.py)

New static method that scans a `body` (list of statements) for `Declaration` nodes and builds `{varname_lower: total_element_count}`. Scalars return count 1; arrays return the product of all dimension sizes.

### 2. Fixed multi-target value distribution

Four copies of the same buggy pattern (`_build_data_map`, `_emit_program`, `_emit_subroutine`, `_emit_subroutine_entry`). Each was replaced with dimension-aware value distribution:

- Build a dimension map from the body/unit declarations using `_get_body_dim_map`
- For each target, consume `n_needed` values based on its array element count
- Assign all consumed values to that target

### 3. Fixed HOLLERITH array initializer priority

In `_emit_declaration`, reordered the conditions so that `len(init_vals) > 1 and dims` (array with multiple values) is checked before `isinstance(first_val, tuple) and first_val[0] == "HOLLERITH"` (single Hollerith value).

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/codegen/generator.py` | Added `_get_body_dim_map` static method; fixed multi-target DATA value distribution in 4 locations; fixed HOLLERITH array initializer priority in `_emit_declaration` |

## 测试结果

```
$ python3 run.py --fc ifort data_trans --int8 --real8 --clean
Phase 4: Run & compare
    [1/1] PASS data_trans
```
