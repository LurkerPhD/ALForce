! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / char_length_21.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no match for ‘operator=’ (operand types are
! ‘f2c::array<f2c::fstring_dyn, 1, f2c::abi>’ {aka ‘f
! ------------------------------------------------------------------------

! { dg-do run }
program rabbithole
   implicit none
   character(len=:), allocatable :: text_block(:)
   integer i, ii
   character(len=10) :: cten='abcdefghij'
   character(len=20) :: ctwenty='abcdefghijabcdefghij'
   ii = -6
   text_block = [character(len=ii) :: cten, ctwenty]
   if (any(len_trim(text_block) /= 0)) STOP 1
end program rabbithole
