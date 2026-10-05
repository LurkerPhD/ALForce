C gap_blockdata_equiv_data.f -- source: benchmarks/NASTRAN-95/source/bd/gptabd.f
C EDD cycle: gptabd  failure: DIFF (D01-01-1A, 21 diffs)
C
C 根因: BlockDataPass._collect_hir_data 的 var_to_group 只映射 COMMON
C       直接成员名. BLOCK DATA 中 EQUIVALENCE 别名数组接收的 DATA 初始化
C       (DATA E1 /.../ 其中 EQUIVALENCE (E1(1),E(1)), E 是 /COMMON/ 成员)
C       因别名名 e1 不在 var_to_group 中被静默丢弃 (gidx is None ->
C       continue). 生成的 BLOCK DATA constructor 只初始化 COMMON 标量,
C       E 数组保持全零, 运行时元素数据错误 (gptabd.f 中即 /GPTA1/ E(2150)
C       全零 -> 触发 ERRTRC 提前终止).
C
C Fortran:   通过 (输出 2 11 12 13 14 21 22 23 24)
C alforce:   失败 (生成的 constructor 缺少 E1/E2 的 DATA, E 全零 -> DIFF)
      BLOCK DATA BLKD
      INTEGER NELEM, E(8)
      INTEGER E1(4), E2(4)
      COMMON /BLKA/ NELEM, E
      EQUIVALENCE (E1(1),E(1)), (E2(1),E(5))
      DATA NELEM /2/
      DATA E1 / 11, 12, 13, 14 /
      DATA E2 / 21, 22, 23, 24 /
      END
      EXTERNAL BLKD
      INTEGER NELEM, E
      COMMON /BLKA/ NELEM, E(8)
      PRINT *, NELEM, E(1), E(2), E(3), E(4),
     1          E(5), E(6), E(7), E(8)
      END
