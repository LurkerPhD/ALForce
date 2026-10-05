! gap_write_unit_array_element_2_variant.f90 — discriminating variant
! 判别变体:gap_write_unit_array_element_2 的修复必须读取"符号表/表达式"
! 这一权威,而不是针对当前实例打补丁。本变体专门让下列代理修法失败:
!   1. 硬编码数组名 SCR(名字特判)        → 变体用 IOUNITS
!   2. 用数组首元素 IOUNITS(1) 当 unit   → 变体用下标 3(值 403 ≠ 101)
!   3. 用下标字面量 3 当 unit            → 变体用 IOUNITS(3)=403(≠3)
!   4. 只修 REWIND 不修 BACKSPACE/ENDFILE→ 变体覆盖全部三种位置语句
! 修复前 alforce 对每个位置语句都丢失数组元素下标(OPEN/CLOSE 甚至把
! 下标 1 误当 unit 值),生成的 C++ 编译失败;修复后所有 unit 槽都必须
! 是 IOUNITS(3) 的数组元素访问。
!
! Fortran:   通过 (编译并运行,输出 GAP WRITE UNIT ARRAY ELEM 2 VARIANT PASSED)
! alforce:   修复后转换+构建+运行通过
      MODULE GAP_WRITE_UNIT_ARR_ELEM_2_VAR_MOD
      IMPLICIT NONE
      INTEGER :: IOUNITS(5)
      END MODULE GAP_WRITE_UNIT_ARR_ELEM_2_VAR_MOD

      PROGRAM GAP_WRITE_UNIT_ARRAY_ELEM_2_VARIANT
      USE GAP_WRITE_UNIT_ARR_ELEM_2_VAR_MOD
      IMPLICIT NONE
      INTEGER :: IOCHK, I, J, II, JJ
      REAL :: X, XX
      IOUNITS = (/101,102,103,104,105/)
      IOUNITS(3) = 403
      OPEN (IOUNITS(3),STATUS='SCRATCH',FORM='UNFORMATTED',ACTION='READWRITE',IOSTAT=IOCHK)
      IF (IOCHK /= 0) THEN
         WRITE(*,*) 'OPEN FAILED'
         STOP 1
      ENDIF
      I = 7
      J = 8
      X = 9.5
      WRITE(IOUNITS(3)) I, J, X
      REWIND (IOUNITS(3))
      READ(IOUNITS(3)) II, JJ, XX
      IF (II /= I .OR. JJ /= J .OR. ABS(XX-X) > 1.0E-6) THEN
         WRITE(*,*) 'REWIND VERIFY FAILED', II, JJ, XX
         STOP 2
      ENDIF
      BACKSPACE (IOUNITS(3))
      READ(IOUNITS(3)) II, JJ, XX
      IF (II /= I .OR. JJ /= J .OR. ABS(XX-X) > 1.0E-6) THEN
         WRITE(*,*) 'BACKSPACE VERIFY FAILED', II, JJ, XX
         STOP 3
      ENDIF
      ENDFILE (IOUNITS(3))
      REWIND (IOUNITS(3))
      READ(IOUNITS(3)) II, JJ, XX
      IF (II /= I .OR. JJ /= J .OR. ABS(XX-X) > 1.0E-6) THEN
         WRITE(*,*) 'ENDFILE VERIFY FAILED', II, JJ, XX
         STOP 4
      ENDIF
      CLOSE (IOUNITS(3),STATUS='DELETE')
      WRITE(*,*) 'GAP WRITE UNIT ARRAY ELEM 2 VARIANT PASSED'
      END
