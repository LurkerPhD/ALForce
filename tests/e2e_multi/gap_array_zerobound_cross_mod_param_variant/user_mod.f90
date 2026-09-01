! gap_array_zerobound_cross_mod_param_variant — discriminating variant
! 针对"特判占位 extents 字符串 '(0)-(0)+1'"这类代理修法的判别变体。
! 主测试 (gap_array_zerobound_cross_mod_param) 的占位形态是
!   INTEGER(LONG) :: CCELDT(0:N-1)  →  ast_to_hir 占位 extent "(0)-(0)+1"
! 本变体的占位形态不同但根因相同（模块变量 explicit-shape 上界引用
! 跨模块 kind-parameterized PARAMETER 表达式）:
!   AA(1:N)    → 下界 1 时占位 flatten 成单值 "0"
!   BB(2:N+1)  → 占位 "(0)-(2)+1"
! 只特判 "(0)-(0)+1" 的代理修法在本变体上静默失效（数组仍 1 元素或
! 错误大小）；权威修法（DeclResolutionPass 修正符号表数组布局后同步
! ModuleUsePass 的 module_vars 快照）对任意占位形态一致生效。
! 同时验证 implied-DO 初始化边界引用跨模块 PARAMETER 的折叠:
!   AA = (/(7, I=1, N)/), BB = (/(3, I=2, N+1)/)
!   （主测试的 (/(0,I=0,N-1)/) 与本变体同为 HirImpliedDo,end 为
!    HirBinaryOp 跨模块 PARAMETER 表达式 —— 只修 extents 而初始化
!    全零落空时,AA/BB 的哨兵值检测失败。）
!
! Fortran:   通过 (gfortran 编译运行, exit 0, 输出 PASS)
! deepf2c:   修复后 PASS (AA 16 元素全 7, BB 16 元素全 3)
      MODULE GAPVAR
      USE GAPKIND, ONLY : LONG
      USE GAPCONST, ONLY : N
      IMPLICIT NONE
      INTEGER :: I
      INTEGER(LONG) :: AA(1:N) = (/(7,I=1,N)/)
      INTEGER(LONG) :: BB(2:N+1) = (/(3,I=2,N+1)/)
      END MODULE GAPVAR

      PROGRAM MAIN
      USE GAPVAR, ONLY : AA, BB
      IMPLICIT NONE
      INTEGER :: I, OK
      OK = 1
      DO I = 1, 16
         IF (AA(I) /= 7) OK = 0
      ENDDO
      DO I = 2, 17
         IF (BB(I) /= 3) OK = 0
      ENDDO
      IF (OK == 1) THEN
         PRINT *, 'PASS: AA(1:16)=7, BB(2:17)=3'
      ELSE
         PRINT *, 'FAIL: AA or BB wrong size or init'
      ENDIF
      END PROGRAM MAIN
