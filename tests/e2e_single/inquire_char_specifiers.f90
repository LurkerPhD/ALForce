! INQUIRE 的四个 CHARACTER 值说明符 (ACTION/POSITION/DELIM/PAD) 必须与 gfortran 逐字一致。
!
! 判据是对拍参考编译器的输出, 不是写死期望值 —— 四个词的取值是处理器相关的,
! 只有「与配对编译器同答」才是可判的。(结构性的两条 —— 「四个说明符都发射了」
! 与「每个值说明符都到达 HIR」—— 留在 unit/e2e 之外的形态类里。)
      PROGRAM GAPINQCHAR
      CHARACTER(LEN=20) :: ACT, POS, DL, PD
      OPEN(UNIT=17, FILE='d.txt', STATUS='REPLACE', ACTION='READWRITE')
      INQUIRE(UNIT=17, ACTION=ACT, POSITION=POS, DELIM=DL, PAD=PD)
      WRITE(*,'(A)') 'act=['//TRIM(ACT)//']'
      WRITE(*,'(A)') 'pos=['//TRIM(POS)//']'
      WRITE(*,'(A)') 'del=['//TRIM(DL)//']'
      WRITE(*,'(A)') 'pad=['//TRIM(PD)//']'
      CLOSE(17, STATUS='DELETE')
      END
