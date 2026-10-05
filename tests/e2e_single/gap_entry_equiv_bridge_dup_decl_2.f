C gap_entry_equiv_bridge_dup_decl_2.f
C 来源: benchmarks/NASTRAN-95/source/mis/rand2.f (SUBROUTINE RAND2 + ENTRY RAND2A)
C 生产周期: baseline  失败: BUILD_FAIL
C   f2c_log/baseline.log 唯一编译错误:
C     rand2.cpp:704:18: error: conflicting declaration 'f2c_integer& itb1'
C     (rand2a ENTRY 函数体内 itb1 先被声明为 `auto itb1 = f2c::arr<...>(...)`
C      数组视图, 又被声明为 `f2c_integer& itb1 = *reinterpret_cast<...>(&itb2 + 0)`
C      标量引用 → 同一函数内同名变量重复声明; 主函数 rand2 无此问题)
C Fortran:   通过 (gfortran 编译运行 exit 0, stdout 自检 PASS)
C alforce:   失败 (生成的 C++ 报 conflicting declaration 'f2c_integer& itb1')
C
C 根因 (src/lowering/entry_hir.py + src/lowering/equiv_hir.py):
C   生产 rand2.f 有两个 EQUIVALENCE 组共享 bridge 变量 ITB:
C     EQUIVALENCE (ITB1(1),ITB(1)), (ITB2(1),ITB(138))
C   且 ITB1/ITB2 带 DATA 初始化 (DATA 使成员隐式 SAVE)。
C   无 DATA 的等价最小案例 (gap_entry_equiv_bridge_dup_decl) 在
C   602ba050 重构 (equivalence buffers as raw char storage) 后已不再触发;
C   本案例在 bridge EQUIVALENCE 之上增加 DATA 初始化, 复现当前 baseline
C   失败: ENTRY 路径 (entry_hir.py 调用 emit_equiv_aliases + _apply_data_inits)
C   对 DATA 初始化的 bridge 成员同时发出数组视图 (auto itb1 = arr(...)) 与
C   标量引用 (f2c_integer& itb1 = ...(&itb2 + 0)) → conflicting declaration。
C   单一 EQUIVALENCE 组 + DATA (无 bridge) 不触发 (varF 验证), 故 bridge
C   + DATA + ENTRY 三要素缺一不可。
      PROGRAM GAPMAIN
      CALL GAPSUB
      CALL GAPENT
      END
      SUBROUTINE GAPSUB
      INTEGER ITB(10), ITB1(5), ITB2(10), RES
      EQUIVALENCE (ITB1(1),ITB(1)), (ITB2(1),ITB(6))
      DATA ITB1 / 42, 43, 44, 45, 46 /
      DATA ITB2 / 57, 58, 59, 60, 61, 62, 63, 64, 65, 66 /
      ITB1(1) = 42
      ITB2(1) = 57
      RETURN
      ENTRY GAPENT
      RES = ITB1(1) + ITB2(1)
      PRINT *, RES
      IF (RES .EQ. 99) THEN
          PRINT *, 'PASS'
      ELSE
          PRINT *, 'FAIL'
      END IF
      RETURN
      END
