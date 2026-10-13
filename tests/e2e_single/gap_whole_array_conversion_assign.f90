! gap_whole_array_conversion_assign.f90
!
! 症状(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran round 17):
!   一条**整数组赋值**, 右端是对**整数组**施加的元素级内建类型转换
!   (REAL(数组, kind) / DBLE(数组)):
!
!     real(RK),dimension(:),allocatable    :: tmp
!     real(real32),dimension(:),allocatable :: vec
!     if (allocated(tmp)) vec = real(tmp,real32)
!
!   降级成"逐元素 lambda 的隐含 DO" (f2c::ido) 之后**直接赋给容器**,
!   容器把它当标量:
!
!     vec = f2c::ido(1, f2c::size<f2c_i4>(tmp), [&](int _i) -> auto{
!               return static_cast<f2c_r4>(f2c::real(tmp(_i), 4)); });
!
!   g++ 报(baseline 中逐字相同, json_value_module.cpp:6360/6376/6382):
!     error: invalid 'static_cast' from type
!            'const f2c::implied_do<...::<lambda(int)> >' to type 'float'
!       for (ptrdiff_t i = 0; i < n; ++i) *_elem_ptr(i) = static_cast<T>(val);
!
! 来源: benchmark/016-json-fortran/json-fortran/src/json_value_module.F90
!   json_get_real32_vec(:8931) `if (allocated(tmp)) vec = real(tmp,real32)`
!   json_get_real32_vec_by_path(:8955) `tmp_default = real(default,RK)`
!   json_get_real32_vec_by_path(:8961) `if (allocated(tmp)) vec = real(tmp,real32)`
!   本轮 baseline(build_jsonfortran/f2c_log/baseline.log, round 17)
!   这一族共 3 条 error, 与上述 3 处一一对应, 报错点分别在
!   src/json_value_module.cpp:6360 / 6376 / 6382 (g++ 归到
!   src/runtime/fortran_descriptor.h:389).
!
! 对照(实测, 说明本条与已修族不同):
!   同一个 f2c::ido 表达式当**实参**传出去是可编译的 ——
!   tests/e2e_single/elemental_conversion_whole_array.f 里的
!   `dsumr(N, REAL(SX))` 走 void* 实参重载, implied_do 在那条路径上
!   被物化成数组. 因此"整数组转换"并非整体不可用, 失败只在
!   **整数组赋值**这条消费路径(fortran_array::operator=).
!   本条在 baseline 中仍然报错, 未被上述案例覆盖.
!
! 自检: 转换结果按元素打印并与期望值比较, 全部相符才算正确.
!
! 定位方向(仅陈述事实, 不下结论):
!   * 生成端: src/lowering/expr_hir.py 对【整数组内建转换】物化 f2c::ido 临时量
!     (与之相邻的整数组赋值路径 src/lowering/stmt_hir.py 走 to_arr()).
!   * 消费端: src/runtime/fortran_descriptor.h 的
!     fortran_array::operator=(const U&) 走 _has_to_arr 分支失效后的
!     static_cast<T>(val) 单元素分支 (报错行 389 即此处).
!   两侧谁是修复点由 TDD 阶段按语义权威认定; 本案例只固定症状与可复现性.

PROGRAM GAP_WHOLE_ARRAY_CONVERSION_ASSIGN
  IMPLICIT NONE
  INTEGER, PARAMETER :: N = 4
  INTEGER :: IVEC(N)
  REAL(8) :: DVEC(N)
  REAL(4), ALLOCATABLE :: RVEC(:)
  REAL(4), ALLOCATABLE :: SVEC(:)
  LOGICAL :: OK
  INTEGER :: I

  DO I = 1, N
     IVEC(I) = I
     DVEC(I) = 0.5D0 * I
  END DO

  ALLOCATE(RVEC(N), SVEC(N))

  ! (1) INTEGER 整数组 -> REAL(4) 整数组 (拓宽 + 类型转换)
  RVEC = REAL(IVEC, 4)

  ! (2) REAL(8) 整数组 -> REAL(4) 整数组 (缩窄)
  SVEC = REAL(DVEC, 4)

  OK = .TRUE.
  DO I = 1, N
     IF (RVEC(I) /= REAL(I, 4)) OK = .FALSE.
     IF (SVEC(I) /= REAL(0.5D0 * I, 4)) OK = .FALSE.
  END DO

  WRITE (*, '(A,4F8.2)') ' rvec =', RVEC
  WRITE (*, '(A,4F8.2)') ' svec =', SVEC
  IF (OK) THEN
     WRITE (*, '(A)') ' PASS'
  ELSE
     WRITE (*, '(A)') ' FAIL'
  END IF

  DEALLOCATE(RVEC, SVEC)
END PROGRAM GAP_WHOLE_ARRAY_CONVERSION_ASSIGN
