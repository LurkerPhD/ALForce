# gap_gfortran_desc_zero_span

- **Source**: `dftbplus` (`app/modes/modes.F90`, `src/dftbp/io/hsdutils.F90:1890,1932`)
- **Affected CTest cases**: `app/modes/C6H6_eigvec`, `app/modes/C6H6_ir`, `app/modes/C24O6H8_atoms`, `app/modes/C24O6H8_select`
- **Root cause**: When native gfortran populates an `integer, allocatable, intent(out) :: x(:)` via `x = pack([(ii, ii = 1, 5)], mask)` (with allocatable `mask`), gfortran 15 leaves `descriptor.span == 0` while `descriptor.dtype.elem_len == sizeof(integer)` (4 under i4, 8 under i8).
- In `src/alforce/runtime/fortran_descriptor.h`, `fortran_array::_elem_span()` returns `span` directly without falling back to `dtype.elem_len`, so `_elem_ptr(flat_off)` evaluates `data + flat_off * 0` and every element access returns element 0.
- This caused:
  - `modesToPlot(:)` to print `1 1 1 ...` / `9 9 9` and `dynMatrix(:, modesToPlot)` to repeat the first selected column;
  - `iMovedAtoms(ii)` to always return `iMovedAtoms(1)`, corrupting `intensities` and `scattering` in `C6H6_ir`.
- Patching `span = 4` in gdb on `modestoplot` and `imovedatoms` after `initprogramvariables` made all four failing `app/modes/*` tests agree with their `_vibrations.tag` references (max abs diff `5.57e-8` on `C6H6_eigvec`, `1.91e-10` on `C6H6_ir`, `1.04e-12` on `C24O6H8_atoms`, `1.94e-13` on `C24O6H8_select`).
- Note for TDD: zero-length `character(0)` arrays legitimately have both `span == 0` and `dtype.elem_len == 0`; the fallback applies when `span == 0` and `dtype.elem_len > 0`.
