C gap_wh_int2a8.f — Source: benchmarks/NASTRAN-95/source/mis/int2a8.f
C Siege cycle: int2a8  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C A CHARACTER*8 array parameter (K8(1)) in an ENTRY function is emitted
C as a scalar f2c::fstring<8>& reference instead of an array.  When the
C entry body does K8(1) = TEMP where TEMP is likewise CHARACTER*8, the
C codegen emits k8[(1 - 1)] = temp which tries to index into a scalar
C fstring<8> — fstring<8> has no operator[] returning char, so the
C assignment fails with 'invalid conversion from fstring<8> to char'.
      SUBROUTINE INT2A8
      CHARACTER*8 K8(1), TEMP
      CHARACTER*1 A(10)
      EQUIVALENCE (TEMP, A(1))
      DATA TEMP / 'HELLO   ' /
      ENTRY INT2K8 (*, K8)
      K8(1) = TEMP
      END

      PROGRAM GAP_WH_INT2A8
      CHARACTER*8 K8(1)
      CALL INT2K8 (*10, K8)
      PRINT *, K8(1)
      GOTO 20
10    PRINT *, 'FAIL'
20    END
