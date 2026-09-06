C PERF_REPRO: MYSTRAN-style verbose pure-literal formatted WRITE (no data list).
C Origin: MYSTRAN CORD_PROC/GP_FORCE_BALANCE write many giant literal-only
C format strings via WRITE(6,'(...)') with NO data values.  deepf2c lowers each
C to a write_builder whose no-data path (write.h _fmt_no_data) runs a FULL
C fortran_format_to_printf + a second string-strip pass even when the format is
C pure literal text.  gfortran compiles the literal to a single stream write.
C Fixed: memoized no-data literal output + bulk emit (1.87x -> 1.07x).
C Fixed 2026-09-06: literal-only no-data WRITE lowers to the f2c::write(unit,
C fmt, f2c::literal) overload, which emits straight to the file (no
C write_builder/memstream) once the unit is in pure-append state — measured
C 239M->~35M instructions for the 4 literal writes x 20k iters; ratio ~0.9x.
C Gate is the global --max-ratio (this header is documentation only).
      PROGRAM PERF_LITERAL_WRITE
      IMPLICIT NONE
      INTEGER I, NITER
      REAL R
      NITER = 20000
      OPEN(UNIT=10, STATUS='SCRATCH')
      DO I = 1, NITER
        WRITE(10,'(" Phase 3: coord system data logic:")')
        WRITE(10,'("  (1) final ref to the basic system")')
        WRITE(10,'("  (2) no circular references")')
        WRITE(10,'(" Array RCORD cols 1-3 3 ref points")')
        R = REAL(I)
        WRITE(10,'("  For system ",I8," pt A is:",3ES14.6)')
     1  I, R, R*2.0, R*3.0
      ENDDO
      CLOSE(UNIT=10)
      END
