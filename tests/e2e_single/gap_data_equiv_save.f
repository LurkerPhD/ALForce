C gap_data_equiv_save.f -- source: benchmarks/NASTRAN-95/source/mis/sbar2.f
C EDD cycle: sbar2  failure: BUILD_FAIL (bisect 20260805)
C
C DATA-initialized SAVE variables that are EQUIVALENCE'd to a local
C array:
C   INTEGER LSUB, LLD
C   EQUIVALENCE (ISHED(1),LSUB), (ISHED(2),LLD)
C   DATA LLD, LSUB / -100, -100 /
C deepf2c emits  static f2c_integer& lsub = -100;  — binding a
C non-const reference to an rvalue → 'cannot bind non-const lvalue
C reference ... to an rvalue' (sbar2.cpp).
C
C Expected (Fortran): the EQUIVALENCE storage holds -100/-100.
      SUBROUTINE GAP_SUB
      INTEGER ISHED(10)
      INTEGER LSUB, LLD
      EQUIVALENCE (ISHED(1),LSUB), (ISHED(2),LLD)
      DATA LLD, LSUB / -100, -100 /
      ISHED(3) = LSUB + LLD
      PRINT *, ISHED(1), ISHED(2), ISHED(3)
      END
      PROGRAM GAP_MAIN
      CALL GAP_SUB
      END
