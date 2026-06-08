      program main
        LOGICAL         XTMAT , XSHTOP, XSHBOT, XTHICK,
     +               XBEAMC, XBEAMD, XBEAME, XBEAMF
      COMMON /ODOPTF/ NPELMO, NPTYP1, NPTYP2,
     +                XTMAT , XSHTOP, XSHBOT, XTHICK,
     +                XBEAMC, XBEAMD, XBEAME, XBEAMF
      LOGICAL         XBEAMS(4)
      EQUIVALENCE    (XBEAMS(1), XBEAMC)
      EQUIVALENCE    (XBEAMS(2), XBEAMD)
      EQUIVALENCE    (XBEAMS(3), XBEAME)
      EQUIVALENCE    (XBEAMS(4), XBEAMF)!共享变量与共享内存地址同时使用时重复定义多个同名变量
      end