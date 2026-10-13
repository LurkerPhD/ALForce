! gap_allocatable_logical_component_condition_variant — 判别变体: **标量 LOGICAL
! 描述符**被当布尔值读, 与"声明在哪儿"无关.
!
! 主案例 gap_allocatable_logical_component_condition 固定的是"派生类型的
! ALLOCATABLE LOGICAL **组件**当条件". 只按那一个形态打补丁的**代理修法**
! (在 lowering 里认出"组件 + allocatable + logical"再补一次解引用)能过主案例,
! 却过不了本变体: 本变体把同一处权威 —— `f2c::scalar_ptr<T>` 在 bool 上下文里
! 读被指向的值 —— 从四种**非组件**声明形态上暴露出来:
!   (a) 模块级 allocatable 标量   (b) 局部 allocatable
!   (c) 局部 pointer             (d) allocatable 哑元
! 并同时覆盖 `.not.` / `.and.` / `.or.` 与赋值右端.
!
! 断言轴: 四种形态全部按布尔值正确求值 ⇒ nbad == 0. 代理修法只要漏掉任一
! 形态, 生成的 C++ 就编不过(描述符被交给需要 bool 的位置), 本变体即失败.
!
! Fortran:   PASS (4 个配置编译+运行, 打印 PASS, stderr 干净)
! alforce:   PASS (仅在 scalar_ptr 的 bool 上下文读值被修复之后)

module gap_alc_flag_m
  implicit none
  logical, allocatable :: mflag        ! (a) 模块级 allocatable 标量
contains

  subroutine use_dummy(d, r)           ! (d) allocatable 哑元
    logical, allocatable, intent(in) :: d
    logical, intent(out)             :: r
    if (d) then
       r = .true.
    else
       r = .false.
    end if
  end subroutine use_dummy

end module gap_alc_flag_m

program gap_allocatable_logical_component_condition_variant
  use gap_alc_flag_m
  implicit none
  logical, allocatable :: lflag        ! (b) 局部 allocatable
  logical, pointer     :: pf           ! (c) 局部 pointer
  logical              :: b
  integer              :: nbad

  nbad = 0

  ! 未分配时 allocated() 为假(不读值), 分配后按值读 —— 与主案例同一顺序
  if (allocated(mflag)) nbad = nbad + 1
  allocate(mflag)
  mflag = .true.
  if (mflag) then
     continue
  else
     nbad = nbad + 1
  end if
  if (.not. mflag) nbad = nbad + 1
  mflag = .false.
  if (.not. mflag) then
     continue
  else
     nbad = nbad + 1
  end if

  allocate(lflag)
  lflag = .true.
  if (lflag) then
     b = .true.
  else
     b = .false.
  end if
  if (.not. b) nbad = nbad + 1

  allocate(pf)
  pf = .true.
  if (pf) then
     b = .true.
  else
     b = .false.
  end if
  if (.not. b) nbad = nbad + 1
  b = pf                              ! 赋值右端读值
  if (.not. b) nbad = nbad + 1

  mflag = .true.
  call use_dummy(mflag, b)            ! 哑元形态
  if (.not. b) nbad = nbad + 1

  ! 复合条件: 描述符与描述符 / 描述符与字面量
  if (mflag .and. lflag) then
     continue
  else
     nbad = nbad + 1
  end if
  if (mflag .or. .false.) then
     continue
  else
     nbad = nbad + 1
  end if

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL', nbad
  end if
end program gap_allocatable_logical_component_condition_variant
