! gap_write_unit_array_element.f90 — 来源: benchmarks/MYSTRAN/Source/UTIL/FILERR.f90
! 生产周期: FILERR  失败: BUILD_FAIL
!
! 根因: WRITE 语句的 unit 参数是数组元素 OUNT(I)（INTENT(IN) 形参数组）。
!       alforce lowering 丢掉了下标，把整个数组 ount 作为 unit 传给
!       f2c::write(ount, fmt)；而 runtime write.h 的 write() 重载第一参数
!       要求 int，f2c::arr<f2c_i4,1> 无法匹配 → g++ 编译失败:
!       "no matching function for call to 'write(f2c::arr<int,1>&,
!         const char [65])'"
!
! Fortran:   通过 (编译并运行，输出消息 + PASSED 自检)
! alforce:   失败 (生成的 C++ 编译失败: write unit 数组下标丢失)
      SUBROUTINE GAP_WRITE_UNIT_ARRAY_ELEM_SUB( OUNT )
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: OUNT(2)
      INTEGER :: I
      DO I=1,2
         WRITE(OUNT(I),900)
         IF (OUNT(2) == OUNT(1)) EXIT
      ENDDO
  900 FORMAT(/,' PROCESSING TERMINATED DUE TO ABOVE FILE OPEN/READ ERRORS.')
      END SUBROUTINE

      PROGRAM GAP_WRITE_UNIT_ARRAY_ELEM
      INTEGER :: UNITS(2)
      UNITS(1) = 6
      UNITS(2) = 6
      CALL GAP_WRITE_UNIT_ARRAY_ELEM_SUB(UNITS)
      WRITE(6,*) 'GAP WRITE UNIT ARRAY ELEM PASSED'
      END
