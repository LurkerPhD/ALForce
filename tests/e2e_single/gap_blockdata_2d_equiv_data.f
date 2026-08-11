C gap_blockdata_2d_equiv_data.f -- source: benchmarks/NASTRAN-95/source/bd/itembd.f
C EDD cycle: itembd  failure: DIFF (D02-02-1A, SOF TOC 打印全 NUL)
C
C 根因: BlockDataPass._equiv_alias_map 只支持一维单下标 EQUIVALENCE 别名
C       (len(indices) != 1 -> continue)。BLOCK DATA 中二维数组别名
C       (EQUIVALENCE (ITEM01(1,1), ITEM(1,1))) 接收的 DATA 初始化
C       (DATA ITEM01 / 4HEQSS, 0, ... /) 无法路由回 COMMON 成员 ITEM,
C       被静默丢弃 (gidx is None)。生成的 BLOCK DATA constructor 只写
C       NITEM, ITEM 数组全零 -> 运行时 SOF ITEM 表为空 (itembd.f 场景:
C       D02-02-1A 的 SUBSTRUCTURE TOC 打印 25 个 NUL 而非 EQSS/BGSS/...).
C
C Fortran:   通过 (输出 25 及 ITEM 前两列的非零值)
C deepf2c:   失败 (生成的 constructor 缺少 ITEM01 的 DATA, ITEM 全零 -> DIFF)
      BLOCK DATA BLKD2D
      INTEGER NITEM, ITEM(7,2)
      INTEGER ITEM01(7,2)
      COMMON /ITEMDT2/ NITEM, ITEM
      EQUIVALENCE (ITEM01(1,1), ITEM(1,1))
      DATA NITEM / 2 /
      DATA ITEM01 / 4HEQSS, 0, 3005002, 1, 1, 0, 32,
     1              4HBGSS, 0, 0, 0, 0, 0, 32 /
      END
      PROGRAM GAP_MAIN2D
      INTEGER NITEM, ITEM(7,2)
      COMMON /ITEMDT2/ NITEM, ITEM
      PRINT *, NITEM
      PRINT *, ITEM(1,1), ITEM(2,1), ITEM(3,1), ITEM(4,1)
      PRINT *, ITEM(1,2), ITEM(2,2), ITEM(3,2), ITEM(4,2)
      END
