C gap_entry_equiv_bridge_dup_decl.f
C 来源: benchmarks/NASTRAN-95/source/mis/rand2.f (SUBROUTINE RAND2 + ENTRY RAND2A)
C 生产周期: baseline  失败: BUILD_FAIL
C   f2c_log/baseline.log 唯一编译错误:
C     rand2.cpp:705:18: error: conflicting declaration 'f2c_integer& itb1'
C     (rand2a ENTRY 函数体内 itb1 先被声明为 `auto itb1 = arr_view(...)`,
C      又被 EQUIVALENCE bridge 路径声明为 `f2c_integer& itb1` 标量引用
C      → 同一函数内同名变量重复声明; 主函数 rand2 无此问题)
C Fortran:   通过 (gfortran 编译运行 exit 0, stdout 自检 PASS)
C alforce:   失败 (生成的 C++ 报 conflicting declaration 'f2c_integer& itb1')
C
C 根因 (src/lowering/entry_hir.py + src/lowering/equiv_hir.py bridge 路径):
C   生产 rand2.f 有两个 EQUIVALENCE 组共享 bridge 变量 ITB:
C     EQUIVALENCE (ITB1(1),ITB(1)), (ITB2(1),ITB(138))
C   主函数 lower 时 bridge 处理 (equiv_hir.py `_p_is_arr` 为真) 生成
C   arr_view 别名, 无重复; 但 ENTRY 路径 (entry_hir.py:729 调用
C   emit_equiv_aliases, symtab=ctx.global_symbols) 中 bridge 处理查
C   symtab.lookup(primary) 得到的数组维度信息缺失, `_p_is_arr` 为假,
C   走 _make_ref_decl 生成 `f2c_integer& itb1` 标量引用, 而 entry_body
C   中 already 存在 `auto itb1 = arr_view(...)` (primary 数组声明) →
C   conflicting declaration。地址表达式 `&itb2` 还错误地对 arr_view
C   对象本身取地址 (不是数据指针)。
      PROGRAM GAPMAIN
      CALL GAPSUB
      CALL GAPENT
      END
      SUBROUTINE GAPSUB
      INTEGER ITB(180), ITB1(137), ITB2(145), RES
      EQUIVALENCE (ITB1(1),ITB(1)), (ITB2(1),ITB(138))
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
C NEEDS_FNO_AUTOMATIC
C 注: 本测试源自 rand2.f, 生产构建用 -fno-automatic (见 build_nastran_manual.sh),
C     局部变量 (ITB/ITB1/ITB2) 跨调用保留。测试参考必须用相同标志编译,
C     否则 gfortran 在 -O2/-O3 下对未 SAVE 局部变量跨调用读取是未定义行为
C     (实测 -O0 保留 / -O1 垃圾 / -O2/-O3 清零), 参考会漂移到 0 FAIL 导致误 DIFF。
