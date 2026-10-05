C gap_baseline — EQUIVALENCE 局部变量 + ENTRY：ENTRY 函数引用未声明的等价变量
C 来源: benchmarks/NASTRAN-95/source/mis/mpyq.f (SUBROUTINE MPYQ + ENTRY MPY1V/MPY2NV/MPY2TV/MPY3T)
C 生产周期: baseline 混合构建 (stem=mis/mpyq)  失败: BUILD_FAIL
C Fortran:   通过 (编译并运行, exit 0)
C alforce:   失败 (生成的 ENTRY 函数编译错误)
C
C 根因: EQUIVALENCE (NZZ,BUF1) 中 NZZ 是纯局部隐式变量(不在 COMMON/参数中)。
C 主函数(MPYQ)生成了 f2c_integer nzz = {0} 声明 + 别名绑定 buf1 = &nzz;
C 但每个 ENTRY 点被拆成独立函数(mpy1v_/mpy2nv_/mpy2tv_/mpy3t_),
C 这些函数复制了别名绑定 buf1 = &nzz,却没有声明 nzz,
C 导致 g++ 报错: 'nzz' was not declared in this scope; did you mean 'zz'?
      SUBROUTINE GAPBASE (A)
      DIMENSION A(1)
      EQUIVALENCE (NZZ, BUF1)
      BUF1 = 3
      A(1) = BUF1
      RETURN

      ENTRY GAPENT (A)
      BUF1 = 5
      A(1) = BUF1
      RETURN
      END

      PROGRAM MAIN
      DIMENSION A(1), B(1)
      CALL GAPBASE (A)
      CALL GAPENT (B)
      PRINT *, 'gap_baseline: A(1)=', A(1), ' B(1)=', B(1)
      IF (A(1) .EQ. 3 .AND. B(1) .EQ. 5) THEN
          PRINT *, 'PASS'
      ELSE
          PRINT *, 'FAIL'
      END IF
      END
