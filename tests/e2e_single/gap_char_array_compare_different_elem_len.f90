! gap_char_array_compare_different_elem_len — comparing two CHARACTER arrays
! whose element types differ in C++ (a deferred-length array vs a fixed-length
! one) must compile element by element.
!
! 判别轴 = 两侧字符数组的**元素类型不同**(`arr<fstring_dyn>` vs `arr<fstring<1>>`)。
! Fortran 比较按值, 元素长度不必相同; 运行时的 `arr == arr` 重载只覆盖同一个 T,
! 跨元素类型没有重载 ⇒ 编不过。
!
! Fortran:   PASS (4 配置编译+运行, 打印 PASS)
! alforce:   FAIL (BUILD_FAIL — no match for 'operator!=' (arr<fstring_dyn,1> and arr<fstring<1>,1>))

program gap_char_array_compare_different_elem_len
  implicit none
  character(len=:), allocatable :: a(:)
  character(len=1), dimension(2) :: b
  allocate(character(len=1) :: a(2))
  a(1) = 'x'
  a(2) = 'y'
  b(1) = 'x'
  b(2) = 'y'
  if (any(a /= b)) then
     print *, 'FAIL'
  else
     print *, 'PASS'
  end if
end program gap_char_array_compare_different_elem_len
