C gap_amgt1t_main.f — test driver (Fortran only, NOT converted to C++)
      PROGRAM GAP_AMGT1T_MAIN
      REAL SQ
      SQ = 2.0
      CALL ALG13(SQ)
      CALL AMGT1T(3)
      CALL APDB2A(3)
      END
