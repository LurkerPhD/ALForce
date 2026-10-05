! gap_module_array_explicit_shape.f90 - module allocatable array passed to
! explicit-shape dummy (array element ref before the call)
! 来源: benchmarks/MYSTRAN/Source/LK4/EIG_LANCZOS_ARPACK_ADAPTIVE.f90
! 生产周期: EIG_LANCZOS_ARPACK_ADAPTIVE  失败: CRASHED (EB-GUYAN-03-LANCZOS)
! Fortran:   通过 (编译并运行)
! alforce:   失败 (CRASHED - descriptor 地址被当作 data 指针传给显式形状 dummy)
!
! 根本原因: 主程序 USE module 的 ALLOCATABLE 数组，先在数组元素引用中读取
! (I_A(I)) 触发 symbol collector 在 unit scope mint 一个 is_array=False 的局部
! 符号，覆盖 module 数组符号；call ABI classifier 因此把该实参判为 scalar，
! 生成 &i_a (descriptor 地址) 而非 .base() (data 指针)。native Fortran 的
! descriptor 被 FILL_MAT 按 data 指针写入 → descriptor 前 8 字节被两个
! int32 覆盖 → 后续读取 data 指针为垃圾 → SIGSEGV。
      PROGRAM GAP_MODULE_ARRAY_EXP
      USE MOD_SPARSE_M, ONLY : I_A, J_A, A
      INTEGER :: NROWS, NTERM, I
      NROWS = 2
      NTERM = 4
      ALLOCATE ( I_A(NROWS+1), J_A(NTERM), A(NTERM) )
! 数组元素引用 - 触发局部符号 mint (关键!)
      I_A(1) = 0
      CALL FILL_MAT ( NROWS, NTERM, I_A, J_A, A )
      DO I = 1, NROWS+1
         PRINT *, I, I_A(I)
      ENDDO
      DO I = 1, NTERM
         PRINT *, J_A(I), A(I)
      ENDDO
      IF (I_A(NROWS+1) == 2*NROWS+1 .AND. A(NTERM) == DBLE(NTERM)) THEN
         PRINT *, 'GAP_SELFCHECK_PASS'
      ELSE
         PRINT *, 'GAP_SELFCHECK_FAIL'
      ENDIF
      END PROGRAM GAP_MODULE_ARRAY_EXP
