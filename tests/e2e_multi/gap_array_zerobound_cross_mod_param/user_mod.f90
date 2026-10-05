! gap_array_zerobound_cross_mod_param — 来源: benchmarks/MYSTRAN/Source/Modules/MODEL_STUF.f03
! 生产周期: Modules/MODEL_STUF  失败: DIFF
!   MYSTRAN benchmark FAIL 103_one_subcase.bdf (47 diffs, 0.0s): LINK 0 解析
!   case-control 时对 CCELDT(0:15) 循环报 `*ERROR 1405: SET ID 20046 NOT FOUND`
!   后提前终止（golden 纯 Fortran 正常运行）。
!
! 根因: 模块级 explicit-shape 数组带"0 下界 + 上界引用跨文件 kind-parameterized
!       PARAMETER"时, 维度折叠失败被回退为 0:
!         INTEGER(LONG) :: CCELDT(0:MELDTS-1)      ! MELDTS 来自 SCONTR.f03,
!                                                  !   INTEGER(LONG), PARAMETER :: MELDTS = 16
!       MELDTS 本身是 `INTEGER(LONG)`（LONG 又来自 PENTIUM_II_KIND）的
!       跨模块 PARAMETER, dim_bound_to_str 对其 `MELDTS-1` 上界折叠返回 None,
!       decl_hir.py 以 `or "0"` 兜底, 生成:
!         f2c_i4 F2C_ABI_MODULE(model_stuf, cceldt)[(0)-(0)+1];   ! 1 元素!
!       （对照: 无 kind 参数的 `INTEGER, PARAMETER :: N` 折叠成功, 生成
!         (16 - 1)-(0)+1 = 16 元素; 同文件模块 PARAMETER 也保留符号名。）
!       于是 SUBCASE_PROC 的 DO I=0,MELDTS-1 循环对 1 元素数组越界读写,
!       读到相邻 BSS 内存 (0x4E4E = 20046) 报 SET NOT FOUND。
!       IOUNT1.f90 的 WRT_BUG(0:MBUG-1) 同样生成 [(0)-(0)+1], 属同一缺陷。
!
! 本测试: GAPCONST(N=16, INTEGER(LONG)) → GAPDIM 里 CCELDT(0:N-1) 与
!   GUARD(0:N-1)（后者全 -1 作哨兵）。主程序写 CCELDT(0:15)=5 后检查
!   GUARD(0:15) 仍为 -1。
!   Fortran:  PASS (CCELDT/GUARD 各 16 元素, 互不干扰)
!   alforce:  FAIL (两数组都被生成 1 元素, CCELDT(1..15) 越界写覆盖
!             GUARD, 或 GUARD(1..15) 越界读非 -1 值)
!
! Fortran:   通过 (gfortran 编译运行, exit 0, 输出 PASS)
! alforce:   FAIL (DIFF: 输出 FAIL)
      MODULE GAPDIM
      USE GAPKIND, ONLY : LONG
      USE GAPCONST, ONLY : N
      IMPLICIT NONE
      INTEGER :: I
      INTEGER(LONG) :: CCELDT(0:N-1) = (/(0,I=0,N-1)/)
      INTEGER(LONG) :: GUARD(0:N-1) = (/(-1,I=0,N-1)/)
      END MODULE GAPDIM

      PROGRAM MAIN
      USE GAPDIM, ONLY : CCELDT, GUARD
      IMPLICIT NONE
      INTEGER :: I, OK
      OK = 1
      DO I = 0, 15
         CCELDT(I) = 5
      ENDDO
      DO I = 0, 15
         IF (GUARD(I) /= -1) OK = 0
      ENDDO
      IF (OK == 1) THEN
         PRINT *, 'PASS: CCELDT(0:15) writable, GUARD intact'
      ELSE
         PRINT *, 'FAIL: GUARD corrupted by CCELDT write'
      ENDIF
      END PROGRAM MAIN
