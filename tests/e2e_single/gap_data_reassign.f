      PROGRAM GAP_DATA_REASSIGN
C     Source: benchmarks/NASTRAN-95/source/mis/cyct2.f
C     Production cycle: cyct1 (mis)  FAIL: DIFF D14-01-1A (FATAL 3040)
C
C     Root cause: deepf2c 把「与 DATA 初值相同的可执行赋值」当成
C     冗余赋值删除（DATA 已初始化 → 赋值被优化掉）。cyct2.f 行 601
C     'SCR3 = 303' 与 DATA SCR3/303 相同，被漏译，导致 BACK 方向
C     SCR3 残留 V1I=104，SSG2B 把输入文件 104(UKV) 当输出写 →
C     SYSTEM FATAL MESSAGE 3040 → 整个运行提前终止。
C
C     Fortran:   通过 (编译并运行)
C     deepf2c:   失败 (DIFF: 生成的 C++ 漏掉 X=5 赋值，输出 7 而非 5)
C
      INTEGER X
      DATA X /5/
C     DATA 初值 5，随后程序控制流中再次赋相同值 5——
C     deepf2c 必须保留此赋值（语义: 恢复初始状态）
      X = 5
      X = 7
      X = 5
      PRINT *, 'RESULT=', X
      END
