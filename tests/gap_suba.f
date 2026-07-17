C gap_wh_suba.f — Source: benchmarks/NASTRAN-95/source/mis/suba.f
C Prod cycle: suba  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL — common_ref cross-type assignment)
C
C Root cause: In COMMON /BLK3/, ARG2 is COMPLEX; in COMMON /BLK1/, DEL
C is REAL. The assignment ARG2 = DEL is valid Fortran (implicit conversion),
C but generated C++ produces:
C   common_ref<f2c_complex> arg2;
C   common_ref<float> del;
C   arg2 = del;  // ERROR: no operator=(common_ref<float>) for common_ref<f2c_complex>
C
C common_ref<T> lacks a cross-type operator=. The fix must dereference
C the RHS value before assignment (e.g., arg2 = static_cast<f2c_complex>(float(del))).
C
      PROGRAM GAP_WH_SUBA
      COMPLEX C
      REAL R
      COMMON /BLKA/ R
      COMMON /BLKB/ C
      R = 3.14
      C = R
      PRINT *, 'PASS: ', C
      END
