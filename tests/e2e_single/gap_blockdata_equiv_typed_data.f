C gap_blockdata_equiv_typed_data.f -- source: benchmarks/NASTRAN-95/source/bd/plotbd.f
C EDD cycle: plotbd  failure: DIFF (D01-02-1A, plot 输出提前终止 ERRTRC/WRTMSG)
C
C 根因: BlockDataPass 的 EQUIVALENCE 别名路由 (_route_target/_alias_target)
C       把 DATA 目标 NPENS(1,1) (INTEGER) 重写为 COMMON 成员位置 data(7)
C       (REAL) 后, DATA 对象的原始类型被丢弃. 下游 bd_emit_data_init
C       (src/cpp_ir/blockdata.py) 用目标位置的成员类型 (REAL) 决定写入
C       类型 -> 生成 *(f2c_real*)(pltdat_+184) = 64 (64.0f, 位模式
C       0x42800000). gfortran 按 DATA 对象自身类型 INTEGER 存储 64
C       (位模式 0x00000040). EQUIVALENCE 是位重叠无类型转换, 同一存储
C       两种位模式 -> 读 /PLTDAT/ 的 plot 模块得到错误值 (plotbd.f 场景:
C       DATA(7,1) 本应为 ~0 次正规浮点, C++ 为 64.0 -> plot 输出 DIFF).
C
C Fortran:   通过 (NPENS(1,1)=64, DATA(7,1)=8.9683102E-44)
C deepf2c:   失败 (C++ 写 64.0f, DATA(7,1)=64.0 -> DIFF)
      BLOCK DATA BLKD
      INTEGER NPENS(20,2)
      REAL DATA(20,2)
      COMMON /PLTDAT/ DATA
      EQUIVALENCE (DATA(7,1),NPENS(1,1))
      DATA NPENS(1,1) / 64 /
      END
      EXTERNAL BLKD
      INTEGER NPENS(20,2)
      REAL DATA(20,2)
      COMMON /PLTDAT/ DATA
      EQUIVALENCE (DATA(7,1),NPENS(1,1))
      PRINT *, NPENS(1,1)
      PRINT *, DATA(7,1)
      END
