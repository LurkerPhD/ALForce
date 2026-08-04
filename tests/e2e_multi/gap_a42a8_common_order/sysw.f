C gap_a42a8_common_order — F2C_COMMON binding member order (writer)
C
C Written FIRST so its members (PAD, NCPW) enter the merged layout
C before sysr.f's DUMMY.  Its own binding F2C_COMMON(sys), pad, ncpw
C is correct (pad at offset 0, ncpw at 160).
      SUBROUTINE SYSW
      COMMON /SYS/ PAD(40), NCPW
      NCPW = 555
      RETURN
      END
