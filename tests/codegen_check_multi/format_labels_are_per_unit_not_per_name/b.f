C 与 a.f **同名**的 SCHK1、**同一个**语句标签 9999, 只有宽度不同:
C SNAME 是 CHARACTER*11 所以 FORMAT 里是 A11。
C
C 两个单元必须各用各的 —— 按单元名合并作用域时, 后收集的会覆盖前一个,
C 于是两边共用一个宽度。判据与推理见 a.f。
      SUBROUTINE SCHK1( SNAME )
      CHARACTER*11       SNAME
      WRITE( *, 9999 )SNAME
 9999 FORMAT( ' ', A11, ' PASSED THE COMPUTATIONAL TESTS (', I6, ' CAL',
     $      'LS)' )
      RETURN
      END
