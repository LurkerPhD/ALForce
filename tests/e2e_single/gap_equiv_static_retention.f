C gap_equiv_static_retention.f — 来源: benchmarks/NASTRAN-95/source/mis/kcone2.f
C 生产周期: kcone2  失败: DIFF (D01-05-1A, retried 3x)
C
C 根因: KCONE2 用 OLDPT1/OLDPT2 (SAVE) 做 SIL 匹配优化: 第二次及之后
C       调用若 ECPT(2)/ECPT(3) 与上次相同, 直接跳到 label 110, 复用
C       上次计算的刚度矩阵 KQN(10,10) (EQUIVALENCE (KQN(1,1),KQE(1,1),
C       KQX(1,1),KQY(1,1)) 的基数组), 不再重算。
C       NASTRAN 以 -fno-automatic 编译 (gfortran), 所有局部变量隐式
C       SAVE → KQN 是静态存储, 跨调用保留 → 第二次调用正确复用。
C       alforce 的 _hoist_equiv_save_storage (src/passes/lower_to_cppir.py)
C       只在 "组内成员显式 SAVE/DATA 或单元有 ENTRY" 时才把 EQUIVALENCE
C       缓冲提升为 file-scope static; 隐式 SAVE (-fno-automatic) 的组
C       缓冲留在函数体内 (f2c::arr 栈对象, 每次调用重建并清零)。
C       结果: C++ 第二次调用走 label 110 但 KQN 全零 → 零刚度矩阵 →
C       求解器报 GRID POINT SINGULARITY → D01-05-1A DIFF。
C
C 本案例用最小模式复现: 局部数组 A(10) 与 B(10) EQUIVALENCE, 第一次
C 调用 (FLAG=0) 填充, 第二次调用 (FLAG=1) 直接读取。Fortran
C (-fno-automatic) 打印 B(5)=5 (存储保留); alforce 生成的 C++ 中 A/B
C 是函数内局部 (每次调用清零), 打印 B(5)=0 → DIFF。
C
C Fortran:   通过 (编译并运行, 输出 5 5)
C alforce:   失败 (DIFF, C++ 输出 0 0)
C NEEDS_FNO_AUTOMATIC
      SUBROUTINE FILLREAD(FLAG)
      INTEGER FLAG
      REAL A(10)
      REAL B(10)
      EQUIVALENCE (A(1), B(1))
      INTEGER I
      IF (FLAG .EQ. 0) THEN
        DO 10 I = 1,10
   10   A(I) = I
      ENDIF
      PRINT *, B(5), A(10)
      END
      PROGRAM GAP_EQUIV_STATIC_RETENTION
      CALL FILLREAD(0)
      CALL FILLREAD(1)
      END
