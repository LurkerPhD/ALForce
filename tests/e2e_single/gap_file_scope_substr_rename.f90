! NEEDS_FNO_AUTOMATIC
! gap_file_scope_substr_rename.f90 — source pattern:
! benchmarks/MYSTRAN/Source/LK2/REDUCE_G_NM.f90 (MYSTRAN all-C++ build)
!
! 生产周期: MYSTRAN TEST4 (allcpp) 失败: BUILD_FAIL (baseline)
!   REDUCE_G_NM.cpp:558:26: error: 'tdof_msg' was not declared in this scope;
!                           did you mean 'tdof_msg_'?
!
! 根因: 语料以 --fno-automatic 构建, 于是同一文件里不同子程序的同名局部量
!   全部落到 file scope, `_disambiguate_file_scope_names`
!   (src/passes/lower_to_cppir.py) 给第二个及以后的重名量改名 (TDOF_MSG ->
!   tdof_msg_)。 声明与表达式引用都读 sym.cpp_name, 但 CHARACTER 子串赋值的
!   目标 (src/lowering/stmt_hir.py 的 _lower_simple_substring_assign) 回退到了
!   原始 Fortran 名 —— 于是赋值的是一处未声明的标识符。
!
! Fortran (-fno-automatic): 通过, 输出 OUTER abcd / INNER wxyz
! alforce: 生成的 C++ 编译失败 ('msg' was not declared / 'msg_' 未使用)
      PROGRAM GAP_FILE_SCOPE_SUBSTR_RENAME
      CALL OUTER
      END

      SUBROUTINE OUTER
      CHARACTER(132) :: MSG
      MSG(1:4) = 'abcd'
      CALL INNER
      WRITE(*,*) 'OUTER ', MSG(1:4)
      END

      SUBROUTINE INNER
      CHARACTER(132) :: MSG
      MSG(1:4) = 'wxyz'
      WRITE(*,*) 'INNER ', MSG(1:4)
      END
