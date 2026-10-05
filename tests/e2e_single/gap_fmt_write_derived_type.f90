! gap_fmt_write_derived_type — 格式化 WRITE 列表中的 derived type 元素未按组件展开
! Source: benchmarks/MYSTRAN/Source/LK1/L1E/ESP.f90
!   SUBROUTINE ESP 的 debug 输出段:
!     WRITE(F06,1261) I,STFKEY(I),STF3(I)
! 1261 FORMAT(1X,I12,I12,I12,I12,3X,1ES21.14)
!   其中 STF3(I) 是 TYPE(INT2_REAL1) = {INTEGER Col_1, INTEGER Col_2, REAL(8) Col_3}
!   （C++ 侧为 struct int2_real1 {f2c_i4 col_1; f2c_i4 col_2; f2c_r8 col_3;}）
!
! Fortran 语义: 格式化 I/O 列表中 derived type 变量（无 defined I/O 时）
! 按组件顺序展开, 每个组件消耗一个数据编辑描述符。
! 因此上述语句输出 I, STFKEY(I), Col_1, Col_2, Col_3 共 5 个值
! （4 个 I12 + 1 个 ES21.14）。
!
! Prod cycle: LK1/L1E/ESP  Failure: DIFF (benchmark SB-VD0114.DAT, 21 diffs)
!   ESP.cpp 生成:
!     f2c::write(F2C_ABI_MODULE(iount1, f06),
!                "(1X,I12,I12,I12,I12,3X,1ES21.14)"), i, stfkey(i), stf3(i);
!   derived type 整体作为单个 write 项传入, write_one_fmt 的 fallback
!   fprintf(fp, "%12d", struct) 只输出 struct 第一个 4 字节（Col_1），
!   Col_2 (STFPNT) 与 Col_3 (STF) 丢失 → F06 每行少两列, 21 diffs。
!
! Fortran:   通过 (输出 5 列, exit 0, 自检输出)
! alforce:   FAIL (C++ 只输出 3 列 → stdout DIFF)

      MODULE GAP_FMT_DERIVED_MOD
      IMPLICIT NONE
      TYPE :: INT2_REAL1
         INTEGER :: COL_1
         INTEGER :: COL_2
         REAL(8) :: COL_3
      END TYPE
      END MODULE

      PROGRAM GAP_FMT_WRITE_DERIVED_TYPE
      USE GAP_FMT_DERIVED_MOD
      IMPLICIT NONE
      TYPE(INT2_REAL1) :: STF3(3)
      INTEGER          :: I
      STF3(1) = INT2_REAL1(1, 2, 3.5D0)
      STF3(2) = INT2_REAL1(4, 5, 6.5D0)
      STF3(3) = INT2_REAL1(7, 8, 9.5D0)
      DO I = 1, 3
         WRITE(*,1261) I, I, STF3(I)
      ENDDO
 1261 FORMAT(1X,I12,I12,I12,I12,3X,1ES21.14)
      WRITE(*,*) 'GAP FMT WRITE DERIVED TYPE PASSED'
      END
