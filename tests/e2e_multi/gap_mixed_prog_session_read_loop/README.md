# gap_mixed_prog_session_read_loop

- Provenance: `benchmark/035-dftbplus/dftbplus/src/dftbp/type/oldskdata.F90` (`parseHybridXcTag`, bisect log `build_dftbplus/bisect_logs/070.log`, 8 TIMEOUTs).
- Root cause:
  1. In DFTB+, `app/dftb+/dftbplus.f90` (`PROGRAM`) and `src/dftbp/type/oldskdata.f90` were converted in the same session with `has_native_external_modules=False`, so `emit_pass.py` / `emitter.py` omitted `#define F2C_MIXED_BUILD` from every generated `.cpp` file (0 occurrences under `build_dftbplus/cpp_candidates/src/`).
  2. During incremental EDD replacement, `src/dftbp/common/file.f90` remained native Fortran and opened the SK file via gfortran's runtime, while `oldskdata.cpp.o` was linked into `dftb+` with `-lgfortran`.
  3. `f2c_sync_fortran_logical_position()` (`src/alforce/runtime/unit_manager.h:420-424`) returns immediately when `F2C_MIXED_BUILD` is undefined, whereas `resync_adopted_read_offset()` (`src/alforce/runtime/unit_manager.h:2089-2109`, called by `read_builder::_init_pread_base()` in `src/alforce/runtime/io.h:2253`) calls `_gfortran_ftell_i8_sub` unconditionally.
  4. Each iteration of the `read(fd, '(A)', iostat=ierr)` loop reads from offset 0 (`pread(fd, buf, 1023, 0)`), never pushes the advanced offset back to the Fortran runtime, and resets `read_offset` back to 0 on the next iteration — an infinite loop (capped at 10 iterations here for deterministic fast failure).
- Expected:
  - Fortran reference (all 4 configs): `PASS` (exit 0, empty stderr).
  - C++ mixed build (before fix): `FAIL found=F iters=10 line=line1` (DIFF).
