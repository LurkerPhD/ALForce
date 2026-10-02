! NEEDS_FNO_AUTOMATIC
! gap_implied_do_loop_var_rename.f90 — source pattern:
! benchmarks/MYSTRAN/Source/LK9/L92/GP_FORCE_BALANCE_PROC.f90 (MYSTRAN all-C++)
!
! 生产周期: MYSTRAN TEST4 (allcpp) 失败: 95 个基准 DIFF (StemState.DIFF)
!   生成码把 WRITE 的 implied-DO lambda 写成
!     f2c::ido(1, 6, [=](f2c_i4 i){ return ...(i__); })
!   —— 参数名 i, 但体内引用的是被改名的 i__。 参数遮蔽不了 i__, 于是每一列
!   都取同一个 (外层) 值, 输出重复/乱码。
!
! 根因: 语料以 --fno-automatic 构建, 同一文件里不同子程序的同名局部量都落到
!   file scope, `_disambiguate_file_scope_names` (src/passes/lower_to_cppir.py)
!   给第二个及以后的重名量改名 (I -> I__)。 表达式引用读 sym.cpp_name, 但
!   implied-DO 的 lambda 参数 (src/lowering/expr_hir.py 的 _implied_do_lambda)
!   用了原始名 —— 参数与体不一致。
!
! Fortran (-fno-automatic): 通过, 输出 1 2 3 4 5 6 / 6 5 4 3 2 1
! deepf2c: 输出重复值 (每一列相同)
      PROGRAM GAP_IMPLIED_DO_LOOP_VAR_RENAME
      CALL OUTER
      CALL OTHER
      END

      SUBROUTINE OUTER
      INTEGER :: I, A(6)
      DO I = 1, 6
         A(I) = I
      END DO
      WRITE(*,'(1X,6I3)') (A(I), I=1,6)
      END

      SUBROUTINE OTHER
      INTEGER :: I, B(6)
      DO I = 1, 6
         B(I) = 7 - I
      END DO
      WRITE(*,'(1X,6I3)') (B(I), I=1,6)
      END
