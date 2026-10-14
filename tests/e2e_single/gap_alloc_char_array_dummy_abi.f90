! gap_alloc_char_array_dummy_abi — an ALLOCATABLE deferred-length CHARACTER
! array dummy must cross the ABI as ONE object (the owning descriptor), with
! no hidden element-length argument.
!
! 判别轴 = 哑元是 `character(len=:), allocatable :: v(:)`。它的元素长度存在
! 描述符里(元素就地更新), 所以它像数值可分配数组一样**整体按地址传**(`&v`),
! 不额外带隐藏元素长度。生成端曾把局部可分配字符数组当普通拥有型 `arr`, 于是
! 调用点物化一个零长元素(`fstring<0>`)的 descriptor 再补一个隐藏元素长度
! ⇒ 实参个数(3) > 形参个数(2) ⇒ 编不过。
!
! Fortran:   PASS (4 配置编译+运行, 打印 PASS)
! alforce:   FAIL (BUILD_FAIL — too many arguments to function '...fill(void*, void*)')

module gap_acd_m
  implicit none
contains
  subroutine fill(vec, ilen)
    character(len=:), allocatable, intent(out) :: vec(:)
    integer, intent(out) :: ilen
    allocate(character(len=3) :: vec(2))
    vec(1) = 'abc'
    vec(2) = 'def'
    ilen = size(vec)
  end subroutine fill
end module gap_acd_m

program gap_alloc_char_array_dummy_abi
  use gap_acd_m
  implicit none
  character(len=:), allocatable :: v(:)
  integer :: ilen
  call fill(v, ilen)
  if (ilen == 2 .and. v(1) == 'abc' .and. v(2) == 'def') then
     print *, 'PASS'
  else
     print *, 'FAIL'
  end if
end program gap_alloc_char_array_dummy_abi
