C gap_elseif_external_decl — Fortran-only stubs for the LAPACK routines
C called by main.f.  Kept OUT of f2c_convert.txt so alforce sees the calls
C as external (fallback forward declarations); the native Fortran objects
C provide the symbols for both the Fortran reference exe and the C++ exe
C (which never links because main.cpp fails to compile).
      SUBROUTINE DPBTRF(UPLO, N, KD, AB, LDAB, INFO)
      CHARACTER UPLO
      INTEGER N, KD, LDAB, INFO
      REAL*8 AB(LDAB, *)
      INFO = 0
      PRINT *, 'DPBTRF called N=', N
      RETURN
      END

      SUBROUTINE DGBTRF(M, N, KL, KU, AB, LDAB, IPIV, INFO)
      INTEGER M, N, KL, KU, LDAB, INFO
      REAL*8 AB(LDAB, *)
      INTEGER IPIV(*)
      INFO = 0
      PRINT *, 'DGBTRF called N=', N
      RETURN
      END
