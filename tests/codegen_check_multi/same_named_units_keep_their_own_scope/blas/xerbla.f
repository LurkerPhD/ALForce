C 与 eig/xerbla.f **同名**的 XERBLA、**同一个** COMMON 块名 /SRNAMC/,
C 但成员是 CHARACTER*10 —— 两个单元必须各用各的长度。
C 推理与语料事实见 eig/xerbla.f。
C CHECK: HAS f2c::fstring<10>
      SUBROUTINE XERBLA( SRNAME, INFO )
      IMPLICIT NONE
      INTEGER            INFO
      CHARACTER*(*)      SRNAME
      CHARACTER*10       SRNAMT
      COMMON             /SRNAMC/SRNAMT
      SRNAMT = 'BLAS10'
      RETURN
      END
