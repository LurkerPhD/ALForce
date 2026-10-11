C `EXTERNAL DISNAN` 的调用方 (LAPACK dgebal/dgeev 家族的位置): 它**没有** USE
C 那个模块, 所以它要的是顶层 disnan_。include 到 la_xisnan.h (只声明
C __la_xisnan_MOD_disnan) 时, 这个 TU 里没有 disnan_ 的声明 —— 正是语料的
C `error: 'disnan_' was not declared in this scope`。
C
C 驱动打印 T/F, 使这条判据也走一次运行。
      SUBROUTINE CALLER( N, A )
      INTEGER            N
      DOUBLE PRECISION   A( N )
      LOGICAL            DISNAN, T
      EXTERNAL           DISNAN
      T = DISNAN( A( 1 ) )
      IF ( T ) THEN
         WRITE(*,'(A)') 'T'
      ELSE
         WRITE(*,'(A)') 'F'
      END IF
      END
