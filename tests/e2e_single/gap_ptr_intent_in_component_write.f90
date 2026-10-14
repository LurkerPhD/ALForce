! gap_ptr_intent_in_component_write — a POINTER dummy with INTENT(IN) may still
! DEFINE its target's component; INTENT(IN) freezes the pointer ASSOCIATION, not
! the pointee (F2018 8.5.10: a pointer dummy with INTENT(IN) shall not have its
! association changed, but the target may be defined when the actual's target is
! not itself protected).
!
! 判别轴 = 哑元同时有 **POINTER + INTENT(IN)**, 体内**写目标的分量**
! (`p%name = nm`)。生成端把 INTENT(IN) 施加成 `const f2c::scalar_ptr<T>`, 于是
! `p->name` 经 `scalar_ptr::operator->() const` 成了 `const f2c::fortran_char`,
! 而 `fortran_char::operator=` 是非 const 成员 ⇒ 任何对目标的写都选不中重载。
!
! 语料(016-json-fortran, json-fortran/src/json_value_module.F90:2210-2220,
! `subroutine json_value_rename(json,p,name)`: `type(json_value),pointer,
! intent(in) :: p` 且 `p%name = name`)。
!
! Fortran:   PASS (4 配置编译+运行, 打印 PASS)
! alforce:   FAIL (BUILD_FAIL — no match for 'operator=' (operand types are
!                       'const f2c::fortran_char' and 'f2c::fstring_view'))

module gap_piic_m
  implicit none
  type :: inner_t
     character(len=:), allocatable :: name
  end type inner_t
contains
  ! POINTER + INTENT(IN): the association is frozen, the target is not.
  subroutine rename(p, nm)
    type(inner_t), pointer, intent(in) :: p
    character(len=*), intent(in) :: nm
    p%name = nm
  end subroutine rename
end module gap_piic_m

program gap_ptr_intent_in_component_write
  use gap_piic_m
  implicit none
  type(inner_t), pointer :: obj
  allocate(obj)
  call rename(obj, 'hello')
  if (obj%name == 'hello') then
     print *, 'PASS'
  else
     print *, 'FAIL'
  end if
  deallocate(obj)
end program gap_ptr_intent_in_component_write
