! gap_unf_write_derived_type.f90 — 来源: benchmarks/MYSTRAN/Source/LK1/L1E/ESP.f90
! EDD cycle: ESP  失败: BUILD_FAIL
!
! 根因: ESP 对 allocatable derived-type 数组 STF3(:) 做无格式写
!       WRITE(SCR(1)) STF3(I)。STF3 元素类型为 TYPE INT2_REAL1
!       (INTEGER(LONG) Col_1 / INTEGER(LONG) Col_2 / REAL(DOUBLE) Col_3,
!       即 C++ struct int2_real1 = {f2c_i4, f2c_i4, f2c_r8})。
!       alforce lowering 生成 f2c::write(unit).unformatted(), stf3(i);
!       write_builder::operator,(T val) 模板以 T=derived type 实例化时,
!       list-directed 分支 write_one_default(val) -> write_default_fp 的
!       fallback 分支对任意 T 调用 val.size()/val.data() —— 这两个成员
!       是字符串专属, derived-type struct 没有 -> g++ 编译失败:
!         "'struct int2_real1' has no member named 'size'"
!         "'struct int2_real1' has no member named 'data'"
!       (unformatted 运行时分支本有 _unf_append_bytes(&val, sizeof(T))
!       的 fallback, 但模板实例化时所有分支都会被编译, 编译期即失败。)
!
! Fortran:   通过 (编译并运行, 输出 GAP UNF WRITE DERIVED TYPE PASSED)
! alforce:   失败 (生成的 C++ 编译失败: unformatted write 的 derived
!            type 元素落入 write_default_fp 的字符串 fallback 分支)
      MODULE GAP_UNF_DERIVED_TYPE_MOD
      IMPLICIT NONE
      TYPE :: INT2_REAL1
         INTEGER :: COL_1
         INTEGER :: COL_2
         REAL(8) :: COL_3
      END TYPE
      END MODULE

      PROGRAM GAP_UNF_WRITE_DERIVED_TYPE
      USE GAP_UNF_DERIVED_TYPE_MOD
      IMPLICIT NONE
      TYPE(INT2_REAL1), ALLOCATABLE :: STF3(:)
      TYPE(INT2_REAL1)              :: TMP
      INTEGER                       :: I, IOCHK
      ALLOCATE(STF3(3))
      STF3(1) = INT2_REAL1(1, 2, 3.0D0)
      STF3(2) = INT2_REAL1(4, 5, 6.0D0)
      STF3(3) = INT2_REAL1(7, 8, 9.0D0)
      OPEN(10,STATUS='SCRATCH',FORM='UNFORMATTED',ACTION='READWRITE',IOSTAT=IOCHK)
      IF (IOCHK /= 0) THEN
         WRITE(*,*) 'OPEN FAILED'
         STOP 1
      ENDIF
      DO I = 1, 3
         WRITE(10) STF3(I)
      ENDDO
      REWIND(10)
      DO I = 1, 3
         READ(10) TMP
         IF (TMP%COL_1 /= STF3(I)%COL_1 .OR. TMP%COL_2 /= STF3(I)%COL_2 .OR. &
             ABS(TMP%COL_3 - STF3(I)%COL_3) > 1.0D-9) THEN
            WRITE(*,*) 'VERIFY FAILED AT', I
            STOP 2
         ENDIF
      ENDDO
      CLOSE(10)
      WRITE(*,*) 'GAP UNF WRITE DERIVED TYPE PASSED'
      END
