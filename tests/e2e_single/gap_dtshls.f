C gap_dtshls — EQUIVALENCE chain mixing REAL and INTEGER arrays of equal
C element size emits an arr_view alias with an uncast int* pointer
C Source: benchmarks/NASTRAN-95/source/mis/dtshls.f
C Prod cycle: baseline (dtshls)  Failure: BUILD_FAIL
C   dtshls.cpp:345:99: error: no matching function for call to
C   'f2c::arr<float>::arr(int*, std::array<int, 1>)'
C     auto qqqinv = f2c::arr_view<f2c_real, 1>(_f2c_equiv_ctm.data() + 1024,
C                                               std::array<int, 1>{360});
C
C Root cause: equiv_hir.py buffer-redirect components choose the shared
C buffer element type from the LAST indexed member processed
C (_chain_cpp_name), and _all_types_same only compares byte sizes — so a
C chain with REAL and INTEGER arrays (both 4 bytes) gets a typed
C f2c_integer buffer.  The _use_typed member-alias path then emits
C arr_view<f2c_real,1>(<int buffer>.data() + off, ...) without the
C reinterpret_cast<f2c_real*>(reinterpret_cast<char*>(...)) wrapper that
C the non-typed path applies, so int* is passed where float* is required.
C
      PROGRAM GAPDTSHLS
      REAL CMT(10), QQQINV(10)
      INTEGER INDX(4)
      EQUIVALENCE (CMT(1), QQQINV(5)), (CMT(2), INDX(1))
      CMT(1) = 1.0
      CMT(2) = 2.0
      PRINT *, 'CMT1=', CMT(1), 'QQQ5=', QQQINV(5)
      PRINT *, 'INDX1=', INDX(1)
      IF (CMT(1) .EQ. 1.0 .AND. QQQINV(5) .EQ. 1.0 .AND.
     1    INDX(1) .EQ. 1073741824) THEN
        PRINT *, 'PASS'
      ELSE
        PRINT *, 'FAIL'
      END IF
      END
