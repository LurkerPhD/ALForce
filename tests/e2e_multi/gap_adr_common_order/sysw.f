C gap_adr_common_order — F2C_COMMON binding member order (writer)
C
C Mirrors adr.f's /BLANK/ view WITHOUT the preceding type declarations,
C so this unit's own binding follows the COMMON statement order exactly:
C F2C_COMMON(sys), bov, mach, app (bov at offset 0).
      SUBROUTINE SYSW
      COMMON /SYS/ BOV,MACH,APP
      BOV = 555
      RETURN
      END
