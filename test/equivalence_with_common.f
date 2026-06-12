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
      EQUIVALENCE    (XBEAMS(4), XBEAMF)
c     EQUIVALENCE 使 XBEAMS(1-4) 与 XBEAMC/D/E/F 共享内存
c     通过 XBEAMC 赋值，验证通过 XBEAMS 可读到相同值
      XBEAMC = .TRUE.
      XBEAMD = .FALSE.
      XBEAME = .TRUE.
      XBEAMF = .FALSE.

      write(6, '(4l2)') XBEAMS(1), XBEAMS(2), XBEAMS(3), XBEAMS(4)

c     反向验证：通过 XBEAMS 赋值，检查 XBEAMC 等是否同步更新
      XBEAMS(1) = .FALSE.
      XBEAMS(3) = .FALSE.
      write(6, '(4l2)') XBEAMC, XBEAMD, XBEAME, XBEAMF
      end