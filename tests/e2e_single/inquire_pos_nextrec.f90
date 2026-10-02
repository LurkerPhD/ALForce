! INQUIRE 的 POS= / NEXTREC= 必须给出正确的记录位置。
!
! 顺序文件上 NEXTREC 随读写前进, REWIND 后回到 1; STREAM 访问下 POS 是
! 1 基(F2018 12.11.1)、NEXTREC 未定义(答 0)。这几条把两种访问方式在同一
! 单元上的状态都钉住 —— 只测其中一种会让"位置永远返回 1"之类的实现通过。
!
! ⚠️ 不测**顺序文件上的 POS=**: 实测 gfortran 答 1, ifort 答 0 —— 对顺序文件
! POS 本就未定义(F2018 只对 STREAM 定义它), 没有跨编译器统一答案, 四配置对拍
! 必然红。NEXTREC 序列与 STREAM 的 POS/NEXTREC 两边一致, 覆盖面不受影响。
!
! 范围与原文严格一致: 只到 CLOSE 为止。**未**覆盖"已关闭单元上的 INQUIRE":
! 实测 gfortran 对关闭的 STREAM 单元答 POS=0, 而 deepf2c 答 1 —— 那是一个
! 独立的差异(可能是缺陷), 不属本迁移的范围, 已单独报告。
! 
      PROGRAM GAPO3
      INTEGER :: P, N
      CHARACTER(LEN=12) :: C
      OPEN(UNIT=10, FILE='gapo3.dat', STATUS='REPLACE', FORM='FORMATTED')
      WRITE(10,'(A)') 'ABCD'
      WRITE(10,'(A)') 'EFGH'
      CLOSE(10)
      OPEN(UNIT=10, FILE='gapo3.dat', STATUS='OLD', FORM='FORMATTED', ACTION='READ')
      INQUIRE(UNIT=10, NEXTREC=N); PRINT '(A,I4)', 'seq open   ', N
      READ(10,'(A)') C
      INQUIRE(UNIT=10, NEXTREC=N); PRINT '(A,I4)', 'seq read1  ', N
      REWIND(10)
      INQUIRE(UNIT=10, NEXTREC=N); PRINT '(A,I4)', 'seq rewind ', N
      ! STREAM: POS 是 1 基(F2018 12.11.1); NEXTREC 未定义 -> 0。
      OPEN(UNIT=13, FILE='gapo3s.dat', STATUS='REPLACE', ACCESS='STREAM')
      INQUIRE(UNIT=13, POS=P, NEXTREC=N); PRINT '(A,2I4)', 'st open    ', P, N
      WRITE(13) 'abcdefgh'
      INQUIRE(UNIT=13, POS=P, NEXTREC=N); PRINT '(A,2I4)', 'st write8  ', P, N
      CLOSE(13, STATUS='DELETE')
      CLOSE(10, STATUS='DELETE')
      END
