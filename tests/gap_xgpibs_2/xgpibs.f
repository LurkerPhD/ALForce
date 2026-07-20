C gap_xgpibs_2 — reduced xgpibs stub with inline bitwise intrinsics
C Source: benchmarks/NASTRAN-95/source/mis/xgpibs.f
      SUBROUTINE XGPIBS
      IMPLICIT INTEGER (A-Z)
      DIMENSION NWPTYP(6),MASKS(10)
      COMMON /XGPIC / NCPW,NBPC,NWPC,MASKHI,MASKLO,
     1                ISGNON,NOSGN,IALLON,MASKS
      COMMON /XGPID / ITAPE,IAPPND,INTGR,LOSGN,NOFLGS,
     1                SETEOR,EOTFLG,IEQFLG
      DIMENSION CORE(10),OS(2)
      EQUIVALENCE (CORE(1),OS(1))
      DATA NWPTYP / 1, 1, 2, 2, 2, 4 /
      DATA NBLANK / 4H    /
      NCPW = 4
      NBPC = 8
      NWPC = 80
      MASKHI = 32767
      ISGNON = ISHFT(1,31)
      NOSGN = NOT(ISGNON)
      IALLON = NOT(0)
      MASKLO = ISHFT(MASKHI,16)
      ITAPE = ISHFT(1,15)
      IAPPND = ISHFT(1,30)
      INTGR = IOR(ISGNON,1)
      LOSGN = ISHFT(1,15)
      NOFLGS = ISHFT(IALLON,-26)
      SETEOR = ISHFT(1,29)
      EOTFLG = ISHFT(1,30)
      IEQFLG = ISGNON
      PRINT *, 'ISGNON=', ISGNON
      PRINT *, 'INTGR=', INTGR
      RETURN
      END
