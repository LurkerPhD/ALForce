! gap_read_ahead_backspace — 来源: benchmarks/MYSTRAN/Source/LK1/L1U/NEXTC0.f90 (stem NEXTC0)
! 生产周期: NEXTC0  失败: DIFF (ELEPRO: PROGRAMMING ERROR, TOO MANY ELEMENTS. LIMIT = 3)
! Fortran:   通过 (编译并运行, 自检 PASS)
! deepf2c:   失败 (混合构建中 C++ f2c::backspace 对 gfortran 打开的 unit 回退失效,
!                     卡片流错位 -> LOADB0 元素计数错误 -> ELEPRO NELE>LELE)
!
! 结构: driver.f90 (native Fortran) 模拟 LOADB0 的 bulk-data 读卡循环:
!       读父卡 -> 记卡号 -> CALL NEXT_OR_BACK (被转换, 模拟 NEXTC0) 检查续行,
!       非续行则 BACKSPACE 回退该行供下一轮重读。3 张连续无续行的卡,
!       正确行为是依次读到卡 1,2,3。
!   readline.f90 (native Fortran)  模拟 MYSTRAN 未转换的 READ_BDF_LINE:
!       gfortran runtime 的 formatted READ (有 read-ahead 缓冲)。
!   nextc_sim.f90 (被转换)         模拟 NEXTC0: READ_LINE 读下一行,
!       NEWTAG==OLDTAG 判定续行, 非续行则 BACKSPACE(UNIT)。
!
! 根因: NEXTC0.cpp 中 BACKSPACE(IN1) 落到 f2c::backspace -> backspace_unit,
!       它以 ftell(内核 offset) 为基准扫描换行符回退; 而 gfortran formatted
!       READ 有 read-ahead, 内核 offset 超前于 gfortran 逻辑记录位置, 且
!       backspace_unit 从不经 _gfortran_ftell/_gfortran_fseek 同步逻辑位置。
!       结果 BACKSPACE 对 Fortran 读取器形同 no-op: 下一轮 native Fortran
!       READ 越过本应回退的行 -> 卡片流错位。
      PROGRAM MAIN
      IMPLICIT NONE
      INTEGER, PARAMETER :: U = 8
      CHARACTER(80) :: CARD1
      INTEGER :: ICONT, I, IOCHK
      INTEGER :: IDS(3)

      ! 构造 3 张连续无续行的 bulk data 卡
      OPEN(9, FILE='cards.txt', STATUS='REPLACE')
      WRITE(9,'(A)') 'CBAR,1,10,1,2'
      WRITE(9,'(A)') 'CBAR,2,10,2,3'
      WRITE(9,'(A)') 'CBAR,3,10,3,4'
      CLOSE(9)

      OPEN(U, FILE='cards.txt', STATUS='OLD', ACTION='READ')
      DO I = 1, 3
         READ(U,'(A)',IOSTAT=IOCHK) CARD1
         IF (IOCHK /= 0) THEN
            IDS(I) = 0
            CYCLE
         ENDIF
         READ(CARD1(6:6),'(I1)') IDS(I)
         ! 检查续行: 被转换的 NEXT_OR_BACK 读下一行, 非续行则 BACKSPACE 回退
         CALL NEXT_OR_BACK(U, ICONT)
      END DO
      CLOSE(U)

      PRINT *, 'IDS =', IDS(1), IDS(2), IDS(3)
      IF (IDS(1) == 1 .AND. IDS(2) == 2 .AND. IDS(3) == 3) THEN
         PRINT *, 'RESULT: PASS'
      ELSE
         PRINT *, 'RESULT: FAIL'
      ENDIF
      END PROGRAM MAIN
