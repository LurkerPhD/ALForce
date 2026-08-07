C     gap_baseline_16.f — 来源: benchmarks/NASTRAN-95/source/mis/mtrxin.f
C     生产周期: baseline (整个 PASS 集合的混合构建)  失败: BUILD_FAIL
C       f2c_log/baseline.log 唯一编译错误:
C         mtrxin.cpp: In function 'void mtrxin_()':
C         mtrxin.cpp:164:96: error: 'buf' was not declared in this scope;
C           did you mean 'bufr'?
C           auto bufr = ...(reinterpret_cast<char*>(buf.data()) + 0), ...{13});
C     Fortran:   通过 (gfortran 编译运行 exit 0, stdout 自检 PASS)
C     deepf2c:   失败 (生成的 C++ 报 'buf' was not declared,
C                 g++ 列偏移 96 与生产 mtrxin.cpp:164:96 完全一致)
C
C 根因 (src/lowering/equiv_hir.py emit_equiv_aliases):
C   mtrxin.f 的三条 EQUIVALENCE 形成桥接链:
C     (BUF(1), BUFR(1))  BUF INTEGER(20) 共享 BUFR REAL(13)
C     (BUFD(1), DB(13))  BUFD DP(2) 共享 DB INTEGER(13)  → DB 大于
C                         primary, 触发 buffer redirect → _f2c_equiv_bufd
C     (BUF(1), DB(2))    BUF 与 DB 链桥接 → BUF 必须重定向进 buffer
C   生成的别名声明顺序为: bufd(→buffer) → db(→buffer) → bufr(→buf)
C     → buf(→bufd)。bufr 的别名引用 buf, 但 buf 自身的重定向声明
C     (auto buf = view(bufd...)) 排在 bufr 之后发出 → g++ 报
C     'buf' was not declared。组间排序只保证 "primary 是别名" 的组
C     后置, 未保证 "member 别名引用的 base 变量(本身也是别名) 先于
C     引用者声明"。修复方向: 发射 alias 前对 base 依赖做拓扑排序,
C     或让 bufr 直接引用 buffer(同 db/bufd 一样)而非经 buf 中转。
      PROGRAM GAPB16
      IMPLICIT INTEGER (A-Z)
      REAL BUFR(13)
      DOUBLE PRECISION BUFD(2)
      DIMENSION BUF(20), DB(13)
      EQUIVALENCE (BUF(1), BUFR(1))
      EQUIVALENCE (BUFD(1), DB(13))
      EQUIVALENCE (BUF(1), DB(2))
      BUFR(1) = 1.0
      BUF(2) = 3
      BUFD(1) = 2.0D0
      PRINT *, BUFR(1), BUF(2), BUFD(1)
      IF (BUFR(1) .EQ. 1.0 .AND. BUF(2) .EQ. 3) THEN
          PRINT *, 'PASS'
      ELSE
          PRINT *, 'FAIL'
      END IF
      END
