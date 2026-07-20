      PROGRAM GAP_IHEX
C Source: benchmarks/NASTRAN-95/source/mis/ihex.f
C Prod cycle: ihex  Failure: CRASHED D01-13-2A (0.4s)
C
C Root cause: EQUIVALENCE (PSGL(1), PARG(1)) where PSGL(96) is
C REAL*4 and PARG(96) is DOUBLE PRECISION.  Fortran EQUIVALENCE
C merges storage to the larger type (768 bytes for 96 doubles).
C deepf2c allocates psgl(96) as REAL*4 (384 bytes), then emits
C parg = reinterpret_cast<f2c_double*>(psgl.data()).  When
C parg is accessed at index 48+, it writes past the buffer.
      DOUBLE PRECISION PARG(96)
      REAL PSGL(96)
      EQUIVALENCE (PSGL(1), PARG(1))
C     Write through PARG at element 55 (byte offset 432+).
C     This should work in Fortran (EQUIVALENCE gives 768 bytes),
C     but in C++ psgl(96) is only 384 bytes.
      PARG(55) = 42.0
      IF (PARG(55) .EQ. 42.0) PRINT *, 'PASS'
      IF (PARG(55) .NE. 42.0) PRINT *, 'FAIL'
      END
