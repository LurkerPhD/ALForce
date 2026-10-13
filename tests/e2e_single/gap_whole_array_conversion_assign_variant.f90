! gap_whole_array_conversion_assign_variant.f90
!
! 与 gap_whole_array_conversion_assign.f90 同一根因, 判别轴的另一面:
! 类型转换的**来源实参**不是本单元的局部数组, 而是 MODULE 过程的一个
! **OPTIONAL 假定形状 (assumed-shape) 数组哑元** —— 即生产里
! json_value_module.F90:8955 的 `tmp_default = real(default,RK)`
! (json_get_real32_vec_by_path, 对应 baseline 的
! src/json_value_module.cpp:6376)。
!
! 生成的 C++ 仍然把 f2c::ido 临时量直接赋给容器 (void* 形参 deref 出的
! arr), 报同一条:
!   error: invalid 'static_cast' from type
!          'const f2c::implied_do<...::<lambda(int)> >' to type 'double'
!
! 存在的意义: 拦住"只按 本地 allocatable 数组 + 定长上界 特判"的代理修复 ——
! 实参换成 假定形状的 void* deref 之后形状完全不同, 而缺陷相同。
!
! 自检: 结果按元素打印并与期望值比较, 全部相符才算正确。

MODULE GAP_WAC_VARIANT_MOD
  IMPLICIT NONE
CONTAINS

  SUBROUTINE CONVERT_OPTIONAL(SRC, DST, HAVE)
    ! SRC 是假定形状的 OPTIONAL 数组哑元 (生产里 default 的形状)
    REAL(4), DIMENSION(:), INTENT(IN), OPTIONAL :: SRC
    REAL(8), DIMENSION(:), ALLOCATABLE, INTENT(OUT) :: DST
    LOGICAL, INTENT(OUT) :: HAVE

    HAVE = PRESENT(SRC)
    IF (HAVE) THEN
       ! 整数组赋值, 右端是对【假定形状哑元】施加的元素级内建转换
       DST = REAL(SRC, 8)
    ELSE
       ALLOCATE(DST(0))
    END IF
  END SUBROUTINE CONVERT_OPTIONAL

  SUBROUTINE CONVERT_ABSENT(DST, HAVE)
    REAL(8), DIMENSION(:), ALLOCATABLE, INTENT(OUT) :: DST
    LOGICAL, INTENT(OUT) :: HAVE
    CALL CONVERT_OPTIONAL(DST=DST, HAVE=HAVE)
  END SUBROUTINE CONVERT_ABSENT

END MODULE GAP_WAC_VARIANT_MOD

PROGRAM GAP_WAC_VARIANT
  USE GAP_WAC_VARIANT_MOD
  IMPLICIT NONE
  REAL(4) :: SRC(3)
  REAL(8), ALLOCATABLE :: DST(:)
  LOGICAL :: HAVE, OK
  INTEGER :: I

  SRC = [1.25, 2.5, 3.75]

  CALL CONVERT_OPTIONAL(SRC, DST, HAVE)
  OK = HAVE .AND. ALLOCATED(DST) .AND. SIZE(DST) == 3
  IF (OK) THEN
     DO I = 1, 3
        IF (DST(I) /= REAL(SRC(I), 8)) OK = .FALSE.
     END DO
  END IF
  IF (ALLOCATED(DST)) THEN
     WRITE (*, '(A,3F8.2)') ' dst =', DST
     DEALLOCATE(DST)
  END IF

  ! 缺席分支: OPTIONAL 实参不存在时也必须走通 (不得读未定义的 SRC)
  CALL CONVERT_ABSENT(DST, HAVE)
  OK = OK .AND. (.NOT. HAVE) .AND. ALLOCATED(DST) .AND. SIZE(DST) == 0
  IF (ALLOCATED(DST)) DEALLOCATE(DST)

  IF (OK) THEN
     WRITE (*, '(A)') ' PASS'
  ELSE
     WRITE (*, '(A)') ' FAIL'
  END IF
END PROGRAM GAP_WAC_VARIANT
