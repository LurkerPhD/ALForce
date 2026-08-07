C gap_entry_shared_tail_label.f
C 来源: benchmarks/NASTRAN-95/source/mis/pretab.f (SUBROUTINE PRETAB +
C       ENTRY TAB + ENTRY TAB1)
C 生产周期: baseline  失败: BUILD_FAIL
C   pretab.cpp:1041:14: error: label 'label_1050' used but not defined
C     (inside void F2C_ABI_PROC(tab1); label_1050 only defined in the
C      pretab/tab functions)
C Fortran:   通过 (编译并运行 exit 0, stdout 自检)
C deepf2c:   失败 (生成的 C++ 编译错误: label used but not defined)
C
C 根因: src/lowering/entry_hir.py lower_entry() 复制 entry body 通过 goto
C   引用的 pre-body label 段时, 只扫描 range(0, body_index) 内的 label。
C   当复制过来的 pre-body 段又 goto 一个位于该 entry 段 RETURN 之后的
C   尾部 label (pretab 的 1050) 时, 该尾部 label 既不在 pre-body range,
C   也不被 shared-tail 机制覆盖 (shared-tail 只扫描 entry body 自身的
C   直接 goto targets), 导致生成的 entry 函数引用未定义的 label。
C   pretab.f 结构: ENTRY TAB1 段开头 ASSIGN 501/GO TO 220 跳回入口之前
C   的 220 段, 220 段内 IF (UP.GT.0...) GO TO 1050 引用尾部错误处理段。
C 复现结构: 本文件 ENTRY GAPENTRY2 段 goto 100 (入口前共享段), 100 段
C   内含 IF (X.GT.5.0) GO TO 999, 而 999 段位于 GAPENTRY2 段的 RETURN
C   之后 —— 生成的 gapentry2 函数有 goto label_999 但无 label_999 定义。
      SUBROUTINE GAPENTRY(X)
      REAL X
      X = 0.0
  100 X = X + 1.0
      IF (X .GT. 5.0) GO TO 999
      RETURN
      ENTRY GAPENTRY2(X)
      GO TO 100
  200 X = X * 2.0
      RETURN
  999 X = X - 5.0
      PRINT *, 'TAIL X=', X
      RETURN
      END
      PROGRAM GAPMAIN
      REAL X
      X = 4.0
      CALL GAPENTRY(X)
      PRINT *, 'MAIN X=', X
      X = 5.0
      CALL GAPENTRY2(X)
      PRINT *, 'MAIN2 X=', X
      END
