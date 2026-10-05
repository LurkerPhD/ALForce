C gap_equiv_data_cross_type.f — 来源: benchmarks/NASTRAN-95/source/mis/strqd2.f
C EDD cycle: strqd2 (mis)  failure: DIFF D01-17-1A (21 diffs)
C
C 根因: strqd2 的 REAL 数组 FRLAST(2) 通过 EQUIVALENCE 与 INTEGER 数组
C       ISHED(7) 重叠（类型不匹配: REAL 数组 ↔ INTEGER 数组元素）。
C       Fortran 里 DATA LSUB,FRLAST / -100, -1.0E30, -1.0E30 / 是编译期
C       一次性初始化, 跨调用保留 (隐式 SAVE)。alforce 能把类型匹配的成员
C       (LSUB=-100, INTEGER) 提升为 file-scope static 数组初始化 (一次),
C       但把类型不匹配的成员 (FRLAST=-1.0E30, REAL ↔ INTEGER) 降级为函数
C       体开头的赋值语句, 每次调用都执行 → 跨调用记忆被重置 → 条件
C       FRLAST.EQ.FRTMEI 永远 false → 每次调用都重新输出表头 (strqd2 中
C       触发 PAGE1 换页) → 输出行数暴增 → DIFF。
C
C Fortran:   通过 (编译并运行, 输出 HEADER 后 SKIP)
C alforce:   失败 (DIFF: 每次调用重置 FRLAST, 输出 HEADER HEADER)
C NEEDS_FNO_AUTOMATIC
      SUBROUTINE CHK(ISUB, FRTMEI)
      INTEGER ISUB
      REAL FRTMEI
      INTEGER ISHED(7)
      INTEGER LSUB
      REAL FRLAST(2)
      EQUIVALENCE (ISHED(1), LSUB), (ISHED(6), FRLAST(1))
      DATA LSUB, FRLAST / -100, -1.0E30, -1.0E30 /
      IF (LSUB .EQ. ISUB .AND. FRLAST(1) .EQ. FRTMEI) THEN
        PRINT *, 'SKIP'
      ELSE
        LSUB = ISUB
        FRLAST(1) = FRTMEI
        PRINT *, 'HEADER'
      ENDIF
      END
      PROGRAM GAP_EQUIV_DATA_CROSS_TYPE
      CALL CHK(1, 5.0)
      CALL CHK(1, 5.0)
      END
