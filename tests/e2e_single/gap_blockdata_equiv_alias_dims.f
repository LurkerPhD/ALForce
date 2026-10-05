C gap_blockdata_equiv_alias_dims.f -- source: benchmarks/NASTRAN-95/source/bd/sdr2bd.f
C EDD cycle: sdr2bd  failure: DIFF (D01-01-1A, 21 diffs, ERRTRC 提前终止)
C
C 根因: BlockDataPass._route_target/_alias_target 把 EQUIVALENCE 别名数组
C       DATA 目标 RFMTS(40) 重写为 COMMON 成员下标形式 sta(1) (EQUIVALENCE
C       (STA(1),RFMTS(1))) 后, 重写只保留 (成员名, 基址), 丢失 DATA 对象
C       RFMTS 自身的声明维度 (1,40). 下游 bd_emit_data_init
C       (src/cpp_ir/blockdata.py) 用目标成员 STA(2) 的维度 (1,2) 做
C       flat_element_offset 数组展开 -> 40 个值按模 2 交替写入 offset
C       0/4 (STA(1)/STA(2) 两个元素), 后续元素全未写, 且 STA(1..2) 被
C       DATA 尾部 20*0 覆盖为 0. sdr2bd.f 中 STA = 'STATICS' 关键字被清零
C       -> DMAP 解析 "IMPROPER KEYWORD STATICS FOR APPROACH PARAMETER"
C       -> ERRTRC/END OF JOB 提前终止.
C
C Fortran:   通过 (输出 11 12 13 14 15 16 17 18)
C alforce:   失败 (RFMTS 值按 STA 维度模 2 交替写 STA(1)/STA(2),
C            REI/DS0/DS1 全零 -> 输出 17 18 0 0 0 0 0 0 -> DIFF)
      BLOCK DATA GAPBD
      IMPLICIT INTEGER (A-Z)
      INTEGER RFMTS(8)
      COMMON /GAPEQ/ STA(2), REI(2), DS0(2), DS1(2)
      EQUIVALENCE (STA(1),RFMTS(1))
      DATA RFMTS / 11, 12, 13, 14, 15, 16, 17, 18 /
      END
      EXTERNAL GAPBD
      INTEGER STA(2), REI(2), DS0(2), DS1(2)
      COMMON /GAPEQ/ STA, REI, DS0, DS1
      PRINT *, STA(1), STA(2), REI(1), REI(2),
     1          DS0(1), DS0(2), DS1(1), DS1(2)
      END
