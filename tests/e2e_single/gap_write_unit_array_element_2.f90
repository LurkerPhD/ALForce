! gap_write_unit_array_element_2.f90 — 来源: benchmarks/MYSTRAN/Source/LK6/SOLVE_PHIZL1.f90
! 生产周期: SOLVE_PHIZL1  失败: BUILD_FAIL
!
! 根因: 无格式 WRITE / REWIND / READ 的 unit 是 USE 导入模块数组的元素 SCR(1)。
!       alforce lowering 经 _unit_str 只取裸名 SCR、丢掉下标 (1)，把整个模块数组
!       作为 unit 传给 f2c::write(scr).unformatted() / f2c::rewind(scr) /
!       f2c::read(scr).unformatted()；而 runtime 的 write/rewind/read 第一参数
!       要求 int，数组无法匹配 → g++ 编译失败:
!       "no matching function for call to 'write(f2c::arr<int,1>&)'"
!       (已有 gap_write_unit_array_element 覆盖带格式 WRITE + 形参数组元素的
!        internal_file 通道；本案例覆盖无格式写 + REWIND/READ + 模块数组元素的
!        _unit_str 通道。)
!
! Fortran:   通过 (编译并运行，输出 GAP WRITE UNIT ARRAY ELEM 2 PASSED)
! alforce:   失败 (生成的 C++ 编译失败: unit 数组下标丢失)
      MODULE GAP_WRITE_UNIT_ARR_ELEM_2_MOD
      IMPLICIT NONE
      INTEGER :: SCR(9) = (/991,992,993,994,995,996,997,998,999/)
      END MODULE GAP_WRITE_UNIT_ARR_ELEM_2_MOD

      PROGRAM GAP_WRITE_UNIT_ARRAY_ELEM_2
      USE GAP_WRITE_UNIT_ARR_ELEM_2_MOD
      IMPLICIT NONE
      INTEGER :: IOCHK, I, J, II, JJ
      REAL :: X, XX
      OPEN (SCR(1),STATUS='SCRATCH',FORM='UNFORMATTED',ACTION='READWRITE',IOSTAT=IOCHK)
      IF (IOCHK /= 0) THEN
         WRITE(*,*) 'OPEN FAILED'
         STOP 1
      ENDIF
      I = 1
      J = 2
      X = 3.5
      WRITE(SCR(1)) I, J, X
      REWIND (SCR(1))
      READ(SCR(1)) II, JJ, XX
      IF (II /= I .OR. JJ /= J .OR. ABS(XX-X) > 1.0E-6) THEN
         WRITE(*,*) 'VERIFY FAILED', II, JJ, XX
         STOP 2
      ENDIF
      CLOSE (SCR(1),STATUS='DELETE')
      WRITE(*,*) 'GAP WRITE UNIT ARRAY ELEM 2 PASSED'
      END
