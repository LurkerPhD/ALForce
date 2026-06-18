# NASTRAN Gap Test Cases

These minimal Fortran 77 test cases exercise syntax patterns found in NASTRAN
source files that the current DeepF2C parser does NOT support.

All files compile successfully with both ifort and gfortran (`-std=legacy`).

## Gap Categories

### 1. Keyword as Identifier (7 files)
Fortran keywords used as subroutine names. Common in NASTRAN where wrapper
subroutines shadow I/O keywords.

| File | Keyword | NASTRAN Files Affected |
|------|---------|----------------------|
| `gap_keyword_open.f`   | OPEN   | `mds/open.f` |
| `gap_keyword_close.f`  | CLOSE  | `mds/close.f` |
| `gap_keyword_read.f`   | READ   | `mds/read.f` |
| `gap_keyword_write.f`  | WRITE  | `mds/write.f` |
| `gap_keyword_rewind.f` | REWIND | `mds/rewind.f` |
| `gap_keyword_format.f` | FORMAT | `mis/format.f` |
| `gap_keyword_print.f`  | PRINT  | `mis/print.f` |

Error: `Expected subroutine name at line X, col 18: '<KEYWORD>'`

Root cause: The lexer returns `KEYWORD` token for these identifiers, and the
parser's `parse_subroutine()` expects an `IDENTIFIER` token, not a keyword.

### 2. BLOCK as Identifier (1 file)
The identifier `BLOCK` used as an array name.

| File | NASTRAN Files Affected |
|------|----------------------|
| `gap_block_identifier.f` | ~35 files in `mis/`, `mds/` |

Error: `Expected BLOCK DATA at line X, col 7: 'BLOCK'`

Root cause: The parser sees `BLOCK` and starts parsing a BLOCK DATA construct,
but then encounters `(` (array subscript) instead of `DATA`.

### 3. .NOT. with Parenthesized Expression (2 files)
The `.NOT.` operator applied to a parenthesized logical or comparison expression.

| File | Pattern |
|------|---------|
| `gap_not_paren_expr.f` | `.NOT. (A .AND. B)` |
| `gap_not_paren_cmp.f`  | `.NOT. (I .GT. 5)` |

Error: `Expected ')' at line X, col 17: '('`

NASTRAN files affected: ~22 files in `mis/` (apdb1, apdb2, cmcase, cyct1, ifp1,
ifppar, mbdpdh, mbreg, ofp1a, plot, rcovc, sdr2c, sgen, shfors, shlsts, squd42,
ssg2, stri32, sumphi, trnsps, xsort2) and `mds/bufchk.f`

Root cause: The Pratt expression parser treats `.NOT.` as a prefix operator with
high binding power. When it encounters `.NOT. (`, it tries to parse `(` as part
of the expression but the sub-expression parser doesn't handle this correctly.

### 4. Spaced Identifier Name + Alternate Return (1 file)
Subroutine name with embedded spaces (which Fortran ignores) combined with
alternate return `*` marker.

| File | NASTRAN Files Affected |
|------|----------------------|
| `gap_spaced_name_altret.f` | `mis/a82int.f`, `mis/int2a8.f`, `mis/na12a8.f`, `mis/na12if.f` |

Error: `Expected DELIMITER at line X, col Y: '*'`

Root cause: The lexer tokenizes spaced names like `A8 2 INT` as three separate
tokens (`A8`, `2`, `INT`). When combined with alternate return syntax `(*)`,
the parser gets confused about the subroutine signature.

### 5. COMMON Block Name with Spaces (1 file)
COMMON block names containing spaces (which Fortran ignores).

| File | NASTRAN Files Affected |
|------|----------------------|
| `gap_common_spaced_name.f` | `mis/endsys.f`, `mis/ifs2p.f`, `mis/wrttrl.f`, `mis/xcsa.f`, `mis/xgpi.f` |

Error: `Expected OPERATOR at line X, col Y: '<NAME2>'`

Root cause: The lexer tokenizes `COMMON /L15 L8/` as `/`, `L15`, `L8`, `/`.
The parser expects `/ name /` (three tokens) but gets four tokens and can't
handle the multi-token name.

## Impact Summary

| Gap | NASTRAN Files Affected |
|-----|----------------------|
| Keyword as subroutine name | ~7 |
| BLOCK as identifier | ~35 |
| .NOT. (expr) | ~22 |
| Spaced name + alternate return | ~4 |
| COMMON spaced name | ~5 |
| **Total unique files affected** | **~73** |

These gaps account for ~73 out of ~150 parse failures in NASTRAN (~49%).
The remaining failures involve other edge cases still being investigated.

## Usage

Compile with gfortran to verify valid Fortran:
```bash
gfortran -std=legacy -fsyntax-only test/nastran_gaps/gap_*.f
```

Test with DeepF2C parser:
```bash
cd /home/lurker/playground/deepf2c
# Note: after rename, use pypy3 run_pipeline.py tests/nastran_gaps/gap_*.f
pypy3 run_pipeline.py test/nastran_gaps/gap_keyword_open.f --to-step parse
```
