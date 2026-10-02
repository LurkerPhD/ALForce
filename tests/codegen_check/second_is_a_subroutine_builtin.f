C CODEGEN_CHECK
C gfortran 的 SECOND 内建是**子程序**形式, deepf2c 必须与之一致。
C
C SECOND 是 gfortran/g77 的 CPU 秒扩展, 而 gfortran **只**接受子程序形式:
C
C     CALL SECOND(t)     -> 内建(_gfortran_second_sub)
C     S = SECOND()       -> 普通的 EXTERNAL 函数
C
C NASTRAN-95 用的是第一种 —— mds/nastran.f90 有 `CALL SECOND (SYSTM(18))` ——
C 参考构建由编译器内建提供(实测: nm bin/nastran 有 `U _gfortran_second_sub`,
C 没有 second_)。deepf2c 发出对 `second_` 的调用, 而它没有任何定义, 链接失败:
C
C     nastran.cpp:(.text+0x4d34): undefined reference to `second_'
C
C LAPACK 用的是**另一种**形式(TESTING/LIN/cchkaa.F 的 `S1 = SECOND()`), 由构建
C 自带的 INSTALL/second_INT_ETIME 提供。所以这个名字只属于 **CALL 形式**的内建表,
C **不属于**表达式表 —— 两边都放会劫持 LAPACK 的 external 函数。
C
C 判别力: `second_(` 出现即链接失败, 所以 NOT 那条正是缺陷本身; HAS 那条防
C "整个调用被删掉"也能通过。编译由 e2e 的侧证提供(见仓库 tests/e2e_single 里
C 同主题的用法), 这里只钉发射形态。
C CHECK: HAS f2c::second
C CHECK: NOT second_(
      PROGRAM P
      REAL T
      CALL SECOND(T)
      END
