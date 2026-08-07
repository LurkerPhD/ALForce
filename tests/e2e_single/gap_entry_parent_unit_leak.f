C gap_entry_parent_unit_leak.f
C 来源: benchmarks/NASTRAN-95/source/mis/page.f (SUBROUTINE PAGE + ENTRY PAGE1)
C       + benchmarks/NASTRAN-95/source/mis/page2.f (SUBROUTINE PAGE2, 变量 PAGE)
C 生产周期: baseline  失败: BUILD_FAIL
C   page2.cpp:89:5: error: '_ret_page_' was not declared in this scope
C Fortran:   通过 (编译并运行 exit 0, stdout 自检)
C deepf2c:   失败 (生成的 C++ 编译错误: '_ret_pagx_' was not declared)
C
C 根因: src/lowering/entry_hir.py lower_entry() 在 ENTRY 拆分期间设置
C   pass_inst._current_parent_unit_name = <父例程名>, 但恢复上下文时
C   (~350 行) 遗漏了恢复 _current_parent_unit_name。该残留值泄漏到
C   同一批次后续 unit 的 lowering (src/passes/lower_to_cppir.py
C   _build_lower_ctx 读 getattr(self, '_current_parent_unit_name', '')),
C   于是 src/lowering/expr_hir.py _lower_variable 中
C   'if ctx.parent_unit_name and name == ctx.parent_unit_name' 把与残留
C   父例程同名的普通变量误映射为函数返回值变量 _ret_<name>_ (未声明)。
C 复现结构: 本文件含 3 个 unit —— PAGX (SUBROUTINE + ENTRY PAGY) 先被
C   lowering, 残留 _current_parent_unit_name='pagx'; 随后 PAGZ 中变量
C   PAGX (IMPLICIT INTEGER, COMMON 成员) 与残留值同名, 被映射为 _ret_pagx_。
      SUBROUTINE PAGX
      RETURN
      ENTRY PAGY
      RETURN
      END
      SUBROUTINE PAGZ (N)
      IMPLICIT INTEGER (A-Z)
      COMMON /SYS/ PAGX
      PAGX = PAGX + N
      WRITE(*,*) 'PAGX=', PAGX
      END
      PROGRAM MAIN
      CALL PAGZ(1)
      CALL PAGZ(2)
      END
