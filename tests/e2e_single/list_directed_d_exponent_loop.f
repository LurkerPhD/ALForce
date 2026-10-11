! 列表读取必须认得 Fortran 的 `D` 指数, 否则「读到 0 退出」的循环永不终止。
!
! 语料事实: TESTING/EIG/dchkbl.f/dchkba.f/dchkee.f 的驱动循环
!
!      10 CONTINUE
!         READ( NIN, FMT = * )N
!         IF( N.EQ.0 ) GO TO 70
!         ...
!         GO TO 10
!      70 CONTINUE
!
! 靠读到 0 退出, 输入 `dbal.in` 里是 D 指数 (`0.1000D+01`).  C 的 `%lf` 不认
! `D`: 读到 `0.1000` 就停在 `D`, 且 `fscanf` 失败时**一个字符都不消费**, 于是
! 流永久卡在同一个 `D` 上, N 永远是上一次的值, 循环死转 (实测 dgebal_ 被调
! 141495 次, 而参考 0.00 秒跑完).
!
! 自包含: 把 dbal.in 的头两个算例逐字写进临时文件再列表读回, **不需要 stdin**
! (e2e 的判词用 stdin=DEVNULL, 喂不了输入)。判据是逐字对拍 gfortran: 认不出
! `D` 时生成码要么挂起 (TIMEOUT) 要么印出与参考不同的 EX/DONE 行。
      PROGRAM LDLOOP
      IMPLICIT NONE
      INTEGER N, I, J, K
      DOUBLE PRECISION A(8,8), T
      CHARACTER*60 LINES(12)
      DATA LINES /
     $ '  5',
     $ '  0.1000D+01  0.0000D+00  0.0000D+00  0.0000D+00  0.0000D+00',
     $ '  0.0000D+00  0.2000D+01  0.0000D+00  0.0000D+00  0.0000D+00',
     $ '  0.0000D+00  0.0000D+00  0.3000D+01  0.0000D+00  0.0000D+00',
     $ '  0.0000D+00  0.0000D+00  0.0000D+00  0.4000D+01  0.0000D+00',
     $ '  0.0000D+00  0.0000D+00  0.0000D+00  0.0000D+00  0.5000D+01',
     $ '  4',
     $ '  0.0000D+00  0.2000D+01  0.1000D+00  0.0000D+00',
     $ '  0.2000D+01  0.0000D+00  0.0000D+00  0.1000D+00',
     $ '  0.1000D+03  0.0000D+00  0.0000D+00  0.2000D+01',
     $ '  0.0000D+00  0.1000D+03  0.2000D+01  0.0000D+00',
     $ '  0' /
      OPEN(UNIT=7, STATUS='replace', FILE='ldloop_tmp.txt')
      DO 5 I = 1, 12
        WRITE(7,'(A)') LINES(I)
    5 CONTINUE
      CLOSE(7)
      OPEN(UNIT=7, STATUS='old', FILE='ldloop_tmp.txt')
      K = 0
   10 CONTINUE
      READ(7,*) N
      IF (N.EQ.0) GOTO 70
      DO 20 I = 1, N
         READ(7,*) (A(I,J), J = 1, N)
   20 CONTINUE
      K = K + 1
      T = A(1,1) + A(N,N)
      PRINT '(A,1X,I0,1X,I0,1X,I0)', 'EX', K, N, INT(A(1,1)*10.0D0)
      GOTO 10
   70 CONTINUE
      PRINT '(A,1X,I0)', 'DONE', K
      CLOSE(7)
      END
