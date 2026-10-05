! gap_assumed_shape_dummy_abi — caller side of the repro
! Source: benchmarks/MYSTRAN/Source/UTIL/SURFACE_FIT.f90 (current edd-loop stem,
! CRASHED Benchmark/plate_01.DAT, SIGSEGV in __lsq_mystran_MOD_includ <- surface_fit_)
!
! SURFACE_FIT (converted to C++) calls the LSQ_MYSTRAN module (still native
! Fortran) subroutines INCLUD/REGCF, whose dummies XROW/BETA are
!   REAL(DOUBLE), DIMENSION(:)      -- assumed-shape arrays.
! alforce's generated SURFACE_FIT.cpp emits
!   F2C_ABI_MODULE(lsq_mystran, includ)(&wt, xrow.data(), xrow.extent(0), f2c_arg(wi(i)))
! i.e. a raw data pointer + extent int.  But gfortran passes an assumed-shape
! array to a module procedure as a CFI descriptor, not as a bare pointer:
! the extra machine words the callee expects (base_addr, offset, dim[]
! stride/lbound/ubound) are read out of whatever follows the data in memory
! -> out-of-bounds read/write -> SIGSEGV inside __lsq_mystran_MOD_includ.
!
! This PROGRAM reproduces the same call shape (module proc with assumed-shape
! array dummy called from converted code) and crashes identically at runtime.
      PROGRAM DRIVER
      USE LSQ_MIN
      IMPLICIT NONE
      INTEGER :: NUM_FITS, NUM_COEFFS, IERR, I
      REAL(8) :: XI(5), YI(5), WI(5), WO(5)
      DATA XI / 0.0d0, 1.0d0, 2.0d0, 3.0d0, 4.0d0 /
      DATA YI / 0.0d0, 0.0d0, 0.0d0, 0.0d0, 0.0d0 /
      DATA WI / 1.0d0, 2.0d0, 3.0d0, 4.0d0, 5.0d0 /
      NUM_FITS   = 5
      NUM_COEFFS = 2
      CALL FIT_DATA ( NUM_FITS, NUM_COEFFS, XI, YI, WI, WO, IERR )
      WRITE(*,*) 'WO=', WO(1)
      IF (IERR .EQ. 0) THEN
         WRITE(*,*) 'GAP_SELFCHECK_PASS'
      ELSE
         WRITE(*,*) 'GAP_SELFCHECK_FAIL'
      ENDIF
      END PROGRAM DRIVER
