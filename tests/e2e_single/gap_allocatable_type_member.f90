! gap_allocatable_type_member — 派生类型含 ALLOCATABLE 数组成员时，alforce
! 把成员数组生成 C 风格的冒号空界 `f2c_r8 eigen_val[:];`（非法 C++），而非
! 合适的数组表示 → g++ 编译失败。
!
! 来源: benchmarks/MYSTRAN/Source/Modules/MODEL_STUF.f03
!   TYPE EIG_PARAMS_TYPE
!      REAL(DOUBLE)   , ALLOCATABLE :: EIGEN_VAL(:)   ! (NUM_EIGENS)
!      INTEGER(LONG)  , ALLOCATABLE :: MODE_NUM(:)
!      REAL(DOUBLE)   , ALLOCATABLE :: GEN_MASS(:)
!      REAL(DOUBLE)   , ALLOCATABLE :: EIGEN_VEC(:,:)
!   END TYPE EIG_PARAMS_TYPE
!   TYPE(EIG_PARAMS_TYPE), ALLOCATABLE :: EIG_PARAMS(:)
! Prod cycle: LINK0  Failure: BUILD_FAIL
!   LINK0.cpp include 的 Modules/MODEL_STUF.h:
!     error: expected primary-expression before ':' token
!     f2c_real eigen_val[:];
!
! Root cause: 派生类型的 ALLOCATABLE 数组成员在 CppIR 类型生成时发出
! `T member[:];`（f2c::arr 不支持未定界成员），g++ 直接拒绝。
!
! Fortran:   PASS (prints PASS)
! alforce:   FAIL (build: expected primary-expression before ':' token)
MODULE GAP_TYPE_ALLOC_MEMBER_MOD
  IMPLICIT NONE
  INTEGER, PARAMETER :: DBL = 8
  TYPE EIG_PARAMS_TYPE
     REAL(DBL) :: CRIT
     REAL(DBL), ALLOCATABLE :: EIGEN_VAL(:)
     INTEGER,   ALLOCATABLE :: MODE_NUM(:)
     REAL(DBL), ALLOCATABLE :: EIGEN_VEC(:,:)
  END TYPE EIG_PARAMS_TYPE
  TYPE(EIG_PARAMS_TYPE), ALLOCATABLE :: EIG_PARAMS(:)
END MODULE GAP_TYPE_ALLOC_MEMBER_MOD

PROGRAM GAP_PROG
  USE GAP_TYPE_ALLOC_MEMBER_MOD
  IMPLICIT NONE
  ALLOCATE(EIG_PARAMS(1))
  ALLOCATE(EIG_PARAMS(1)%EIGEN_VAL(2), EIG_PARAMS(1)%MODE_NUM(2), EIG_PARAMS(1)%EIGEN_VEC(2,2))
  EIG_PARAMS(1)%CRIT = 1.0D0
  EIG_PARAMS(1)%EIGEN_VAL(1) = 2.0D0
  EIG_PARAMS(1)%MODE_NUM(1) = 3
  IF (EIG_PARAMS(1)%CRIT == 1.0D0 .AND. EIG_PARAMS(1)%EIGEN_VAL(1) == 2.0D0 .AND. EIG_PARAMS(1)%MODE_NUM(1) == 3) THEN
    WRITE(*,*) 'PASS'
  ELSE
    WRITE(*,*) 'FAIL'
  ENDIF
END PROGRAM GAP_PROG
