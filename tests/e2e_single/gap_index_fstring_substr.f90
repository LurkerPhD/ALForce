! gap_index_fstring_substr.f90 — Source: benchmarks/MYSTRAN/Source/UTIL/TO_UPPER.f90
! EDD cycle: UTIL/TO_UPPER  failure: BUILD_FAIL
!
! INDEX(<CHARACTER(26) 常量>, <假定长度虚参的 1 字符子串>) 被 lower 为
!   j = f2c::index(low, in_text.substr(i, i));
! in_text 是 fstring_view, substr(i,i) 返回 std::string,
! 而 runtime 的 index 重载只有 fstring<N>/const char*/char 或
! fstring_view 版本, 缺少 index(const fstring<N>&, const std::string&)
! → g++: no matching function for call to
!       'f2c::index(f2c::fstring<26>&, std::string)'
!
! Fortran:   PASS (编译并运行, 自检输出)
! deepf2c:   FAIL (BUILD_FAIL)
program gap_index_fstring_substr
  implicit none
  character(len=12) :: word
  interface
     function to_upper(in_text) result(rslt)
       character(len=*), intent(in) :: in_text
       character(len=len(in_text)) :: rslt
     end function
  end interface
  word = 'AbC dEf GhI'
  if (to_upper(word) == 'ABC DEF GHI') then
     print *, 'PASS'
  else
     print *, 'FAIL: ', to_upper(word)
  end if
end program

function to_upper(in_text) result(rslt)
  implicit none
  character(len=*), intent(in) :: in_text
  character(len=len(in_text)) :: rslt
  integer :: i, j
  character(26), parameter :: upp = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
  character(26), parameter :: low = 'abcdefghijklmnopqrstuvwxyz'
  do i = 1, len(in_text)
     j = index(low, in_text(i:i))
     if (j > 0) then
        rslt(i:i) = upp(j:j)
     else
        rslt(i:i) = in_text(i:i)
     end if
  end do
end function to_upper
