! gap_char_len_omitted_optional — 函数调用（表达式形态）省略末尾 OPTIONAL 哑元时，
! 隐藏的 CHARACTER 长度槽被塞进了那个 OPTIONAL 槽位，导致**实参整体左移**：
!   integer function name_len(tag, mult)      ! tag CHARACTER, mult OPTIONAL
!   a = [name_len('abcd')]                    ! 省略 mult
! 生成
!   F2C_ABI_MODULE(m, name_len)(f2c_arg("abcd"), 4)
!                     声明是 (void* _p_tag, void* _p_mult, f2c_i4 _f2c_len_tag)
! 即 4 落在 void* 槽里 → g++ "invalid conversion from 'int' to 'void*'"；
! 若两个槽同为 void* 则连编译错误都没有，直接把长度当指针递给被调方（静默错参）。
!
! 根因：语句形态的 CALL 在拼接隐藏长度前会调用 _pad_call_args 补齐被省略的
! 可见槽位（call_hir.lower_call），表达式形态的函数调用在同一个拼接点没有做，
! 于是隐藏长度直接占用了第一个空缺的可见槽。
!
! 来源: benchmark/020-test-drive/test-drive/test/test_select.F90:31 等
!   testsuite = [ new_unittest("always-pass", always_pass), ... ]
!   new_unittest(name, test, should_fail) 的 should_fail 被省略
!   → 长度 11 落在 _p_should_fail 槽（53 处编译错误同一根因）。
!
! Fortran:   PASS (prints 4 then 12)
! alforce:   FAIL (build: invalid conversion from 'int' to 'void*')
module gap_char_len_omitted_optional_m
  implicit none

contains

  integer function name_len(tag, mult)
    character(len=*), intent(in) :: tag
    integer, intent(in), optional :: mult
    name_len = len(tag)
    if (present(mult)) name_len = name_len * mult
  end function name_len

end module gap_char_len_omitted_optional_m


program gap_char_len_omitted_optional
  use gap_char_len_omitted_optional_m
  implicit none
  integer :: a(2)
  a = [name_len('abcd'), name_len('abcdef', 2)]
  print *, a(1), a(2)
end program gap_char_len_omitted_optional
