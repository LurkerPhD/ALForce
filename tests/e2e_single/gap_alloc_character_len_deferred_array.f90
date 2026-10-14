! gap_alloc_character_len_deferred_array — ALLOCATE with a CHARACTER length
! specifier on a deferred-length array must set every element's length.
!
! 判别轴 = `allocate(character(len=<n>) :: vec(<m>))` —— 数组本身就是延迟长度的
! (元素长度未定)。生成码降成 `vec.resize(m); vec.resize_each(n);`; `resize_each`
! 在拥有型容器上存在, 但 ABI 描述符形态 `fortran_array` 上没有 ⇒ 编不过。
!
! Fortran:   PASS (4 配置编译+运行, 打印 PASS)
! alforce:   FAIL (BUILD_FAIL — fortran_array<fstring_dyn,1> has no member 'resize_each')

module gap_acl_m
  implicit none
contains
  subroutine s()
    character(len=:), allocatable :: vec(:)
    allocate(character(len=3) :: vec(2))
    vec(1) = 'abc'
    vec(2) = 'def'
    if (vec(1) == 'abc' .and. vec(2) == 'def') then
       print *, 'PASS'
    else
       print *, 'FAIL'
    end if
  end subroutine s
end module gap_acl_m

program gap_alloc_character_len_deferred_array
  use gap_acl_m
  implicit none
  call s()
end program gap_alloc_character_len_deferred_array
