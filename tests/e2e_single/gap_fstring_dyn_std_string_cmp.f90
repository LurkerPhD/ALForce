! gap_fstring_dyn_std_string_cmp — comparing std::string (from f2c::trim) with
! f2c::fstring_dyn (from f2c::call_char_ret of a CHARACTER(LEN=LEN(dummy))
! function) fails to compile: f2c::fstring_dyn defines comparison operators
! against fstring_dyn, const char*, char, fstring_view, fstring<M>, and
! substr_proxy, but omits std::string overloads (unlike fstring<N>,
! fstring_view, substr_proxy, and fortran_char).
!
! Source: benchmark/028-tblite/tblite/src/tblite/io/molden.f90 (is_mo_key:1703)
!   is_key = trim(left) == lower_string(key)
! Generated C++ (molden.cpp:2858):
!   error: no match for 'operator==' (operand types are 'std::string' and 'f2c::fstring_dyn')
!
! Fortran: PASS (prints "PASS", exit 0)
! alforce: BUILD_FAIL (missing operator== between std::string and f2c::fstring_dyn)
module gap_fstring_dyn_std_string_cmp_mod
   implicit none
contains
   pure function copy_len(input) result(output)
      character(len=*), intent(in) :: input
      character(len=len(input)) :: output
      output = input
   end function copy_len

   pure function matches_key(line, key) result(is_key)
      character(len=*), intent(in) :: line
      character(len=*), intent(in) :: key
      logical :: is_key
      character(len=len(line)) :: left

      left = adjustl(line)
      is_key = trim(left) == copy_len(key)
   end function matches_key

   pure function matches_key_rev(line, key) result(is_key)
      character(len=*), intent(in) :: line
      character(len=*), intent(in) :: key
      logical :: is_key
      character(len=len(line)) :: left

      left = adjustl(line)
      is_key = copy_len(key) == trim(left)
   end function matches_key_rev

   pure function differs_key(line, key) result(diff)
      character(len=*), intent(in) :: line
      character(len=*), intent(in) :: key
      logical :: diff
      character(len=len(line)) :: left

      left = adjustl(line)
      diff = trim(left) /= copy_len(key)
   end function differs_key
end module gap_fstring_dyn_std_string_cmp_mod

program gap_fstring_dyn_std_string_cmp
   use gap_fstring_dyn_std_string_cmp_mod
   implicit none

   if (.not. matches_key("  sym   ", "sym")) error stop 1
   if (.not. matches_key("sym", "sym   ")) error stop 2
   if (matches_key("ene", "sym")) error stop 3
   if (.not. matches_key_rev("  sym   ", "sym")) error stop 4
   if (.not. matches_key_rev("sym", "sym   ")) error stop 5
   if (matches_key_rev("ene", "sym")) error stop 6
   if (differs_key("sym   ", "sym  ")) error stop 7
   if (.not. differs_key("ene", "sym")) error stop 8

   print *, "PASS"
end program gap_fstring_dyn_std_string_cmp
