! gap_allocatable_logical_component_condition — 派生类型的 **ALLOCATABLE LOGICAL
! 组件**被当作条件用时, 生成代码里它仍是描述符 `f2c::scalar_ptr<f2c_l4>`, 未解引用
! 出被指向的 LOGICAL → `error: could not convert '...scalar_ptr<f2c_l4>' to 'bool'`。
!
! 语料(016-json-fortran, 整批全 C++ 的 sweep, build_jsonfortran/f2c_log/baseline.log,
! family `could not convert ... scalar_ptr<f2c_l4> ... to bool` 8x):
!   * src/json_value_module.F90:126
!         logical(LK),allocatable :: log_value          ! json_value 的组件
!     :6491  (json_value_print)      `if (p%log_value) then`
!     :9150  (json_get_logical)      `value = me%log_value`
!   对应生成的 C++(json_value_module.cpp:4152/5595/5904/6586):
!         if (p->log_value) {           // p->log_value 的 C++ 类型是
!                                       //   f2c::scalar_ptr<f2c_l4>
!   对照: 同族 `associated(p%log_value)` / `allocated(p%log_value)` 都已按
!   描述符正确处理(compare the already-green `gap_pointer_dummy_merged_scope_shadow`),
!   只有"把组件当**布尔值**读"这一条漏了解引用。
!
! 根因: 组件带 ALLOCATABLE 时, 其 C++ 表示是描述符 `f2c::scalar_ptr<T>`;
!   作为 IF 条件 / LOGICAL 赋值右端读值时, 该走"解引用到被指向对象"
!   (与指针组件的读值同一条路), 但标量逻辑上下文里没有这条解引用,
!   描述符对象本身被交给需要 bool 的位置。
!
! 判别轴 = 组件是 **ALLOCATABLE LOGICAL** 且被当**条件/值**读。
!   (1) 非 allocatable 的 logical 组件 → 普通 bool, 编得过(对照);
!   (2) allocatable logical 只出现在 allocated()/deallocate() 里 → 编得过;
!   (3) allocatable logical 进 IF 条件 → 失败。本 fixture 固定 (3)。
!
! Fortran:   PASS (4 个配置编译+运行, 打印 PASS, stderr 干净)
! alforce:   FAIL (BUILD_FAIL — could not convert '...scalar_ptr<f2c_l4>' to 'bool')

module gap_json_value_m
  implicit none
  type :: json_value
     logical, allocatable :: log_value   ! 描述符 f2c::scalar_ptr<f2c_l4>
  end type json_value
contains

  subroutine check(p, tag)
    type(json_value),intent(in)  :: p
    character(len=8),intent(out) :: tag
    if (allocated(p%log_value)) then
       ! 把 allocatable logical 组件当条件读 —— 未解引用
       if (p%log_value) then
          tag = 'true'
       else
          tag = 'false'
       end if
    else
       tag = 'unalloc'
    end if
  end subroutine check

  subroutine value_of(p, v)
    type(json_value),intent(in) :: p
    logical,intent(out)         :: v
    ! 把 allocatable logical 组件当右端值读 —— 同一条漏解引用的路
    v = p%log_value
  end subroutine value_of

end module gap_json_value_m

program gap_allocatable_logical_component_condition
  use gap_json_value_m
  implicit none
  type(json_value) :: v
  character(len=8) :: t
  logical          :: b
  integer          :: nbad

  nbad = 0

  call check(v, t)
  if (t /= 'unalloc') nbad = nbad + 1

  allocate(v%log_value)
  v%log_value = .true.
  call check(v, t)
  if (t /= 'true') nbad = nbad + 1
  call value_of(v, b)
  if (.not. b) nbad = nbad + 1

  v%log_value = .false.
  call check(v, t)
  if (t /= 'false') nbad = nbad + 1
  call value_of(v, b)
  if (b) nbad = nbad + 1

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL', nbad
  end if
end program gap_allocatable_logical_component_condition
