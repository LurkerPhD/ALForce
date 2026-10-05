C gap_equiv_data_crosscall.f -- source: benchmarks/NASTRAN-95/source/mis/strqd2.f
C EDD cycle: strqd2 (mis)  failure: DIFF D01-17-1A (21 diffs)
C
C Root cause: strqd2 用 DATA 初始化的标量 LSUB/LLD/FRLAST 通过 EQUIVALENCE
C   与局部数组 ISHED(7) 重叠。NASTRAN 以 -fno-automatic 编译, 这些局部
C   变量是隐式 SAVE (static) 存储, DATA 只在程序启动时初始化一次。它们
C   用于"跨调用记忆上次输出的 subcase/load": LSUB = ISUB 保存, 下次
C   LSUB .EQ. ISUB 时跳过重复的表头输出 (label 156)。
C   alforce 把 EQUIVALENCE 存储载体 ISHED 提升为 file-scope static, 但把
C   DATA 初始化 (lsub = -100; frlast = -1.0E30) 生成为函数体开头的赋值
C   语句, 每次调用都执行 → 跨调用记忆被重置 → LSUB.EQ.ISUB 永远 false →
C   stress check 每次调用都重新输出表头 (TYPE EID MX...), 多出大量行 → DIFF。
C
C 本案例用最小模式复现: DATA 初始化的标量 LSUB 与 INTEGER 数组 ISHED(7)
C   EQUIVALENCE 重叠, 跨调用记忆 subcase 号。Fortran (-fno-automatic) 第二次
C   调用打印 SKIP (LSUB=1 被记住); alforce 每次调用重置 LSUB=-100, 打印
C   HEADER → DIFF。
C
C Fortran:   通过 (编译并运行, 输出 HEADER 后 SKIP)
C alforce:   失败 (DIFF, 每次调用重置 LSUB, 输出 HEADER HEADER)
C NEEDS_FNO_AUTOMATIC
      SUBROUTINE CHK(ISUB)
      INTEGER ISUB
      INTEGER ISHED(7)
      INTEGER LSUB
      EQUIVALENCE (ISHED(1), LSUB)
      DATA LSUB / -100 /
      IF (LSUB .EQ. ISUB) THEN
        PRINT *, 'SKIP'
      ELSE
        LSUB = ISUB
        PRINT *, 'HEADER'
      ENDIF
      END
      PROGRAM GAP_EQUIV_DATA_CROSSCALL
      CALL CHK(1)
      CALL CHK(1)
      END
