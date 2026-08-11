C gap_e_format_scale_carry.f — 1P,E12.5 format with a negative value just below
C -1.0 (-0.99999988): gfortran rounds to -1.00000E+00, deepf2c's runtime
C fortran_e_format() emits -0.00000E-01.
C Source: benchmarks/NASTRAN-95/source/mis/matgpr.f  (line 340
C   FORMAT (5X,5(1X,I8,1X,1A2,1X,1P,E12.5))  — prints PHIA matrix entries)
C Prod cycle: matgen (mis)  Failure: DIFF (D10-02-1A — mode-7 R2 component
C   -0.99999988 printed as -0.00000E-01 instead of -1.00000E+00)
C Root cause: src/runtime/write.h fortran_e_format() scale-factor path.
C   For |val| in (1-5e-7, 1.0): std::log10(absv) is a tiny negative number,
C   floor() yields -1 instead of 0, and the scale>0 branch does
C   snprintf("%.6f", n_mant) which rounds e.g. -0.99999988 to "-1.000000";
C   the code then skips the leading "-0." via s.substr(3), but the string is
C   "-1.000000" so the "1" is lost -> mantissa "-0.00000", exponent -1 ->
C   "-0.00000E-01".  Fortran E-format carry: 9.9999988 -> 1.00000E+00.
C Fortran:   PASS (prints -1.00000E+00)
C deepf2c:   FAIL (prints -0.00000E-01) — DIFF
      PROGRAM GAP_EFORMAT_SCALE_CARRY
      REAL X
      X = -0.99999988
      WRITE(*,'(1P,E12.5)') X
      WRITE(*,'(A)') 'DONE'
      END
