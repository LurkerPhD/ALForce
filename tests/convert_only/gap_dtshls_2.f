C CONVERT_ONLY
C CHECK: NOT arr_view<f2c_real, 1>(_f2c_equiv_
C CHECK: HAS reinterpret_cast<f2c_real*>(reinterpret_cast<char*>(_f2c_equiv_
C
C gap_dtshls_2 — EQUIVALENCE chain mixing REAL and INTEGER arrays of equal
C element size emits an arr_view alias with an uncast int* pointer
C Source: benchmarks/NASTRAN-95/source/mis/dtshls.f
C Prod cycle: baseline (dtshls)  Failure: BUILD_FAIL
C   dtshls.cpp:345:99: error: no matching function for call to
C   'f2c::arr<float>::arr(int*, std::array<int, 1>)'
C     auto qqqinv = f2c::arr_view<f2c_real, 1>(_f2c_equiv_ctm.data() + 1024,
C                                               std::array<int, 1>{360});
C
C Root cause: equiv_hir.py buffer-redirect components pick the shared
C buffer element type from the last indexed member processed, and
C _all_types_same only compares element byte sizes — so a chain mixing
C REAL and INTEGER arrays (both 4 bytes) gets a typed f2c_integer
C buffer.  The _use_typed member-alias path then emits the REAL view as
C arr_view<f2c_real, 1>(<int buffer>.data() + off, ...) without the
C reinterpret_cast<f2c_real*>(reinterpret_cast<char*>(...)) wrapper that
C the non-typed path applies, so int* is passed where float* is required.
C
C The CHECK assertions: the raw int* view must not be emitted, and the
C REAL alias must cast the int buffer through char*.
      PROGRAM GAPDTSHLS2
      REAL CMT(10), QQQINV(10)
      INTEGER INDX(4)
      EQUIVALENCE (CMT(1), QQQINV(5)), (CMT(2), INDX(1))
      CMT(1) = 1.0
      CMT(2) = 2.0
      WRITE(6,*) CMT(1), QQQINV(5), INDX(1)
      END
