! Minimal reproducer from build_openfast (WaveTank batch blocker:
! modules/aerodyn/src/AeroAcoustics_Driver_Subs.f90:313,322 and
! modules/openfast-library/src/FAST_Subs.f90:2608,2630):
!   call WrFileNR(DriverData%unOutFile, DriverData%WriteOutputHdr(1)(1:min(15,ChanLen)))
!   call WrFileNR(y_FAST%UnOu, y_FAST%ChannelNames(1)(1:p_FAST%TChanLen))
!
! When a call actual is a scalar SubstringRef whose base is not a plain
! identifier or ArrayRef/FunctionCall (e.g. a derived-type character array
! component element `d%hdr(1)(1:n)` parsed as SubstringRef(MemberArrayRef),
! or a character literal substring `'hello_world'(1:5)`), OperationPlanPass
! sets `actual_is_substring=True` (`_op_plan_arg.py:553`), while
! `bound_array.py` lowers the expression to `CppFunctionCall(SUBSTRING_VALUE)`
! / `CppFunctionCall(SUBSTRING_FROM_VALUE)` / `CppStringLiteral` instead of
! `CppSubstringRef`.  `_slot_parts` (`_call_slot.py:2943`) then dispatches to
! `_lower_scalar_substring_slot`, which crashes with:
!   ValueError: substring argument has no substring expression
module m_component_array_substring_actual
  implicit none

  type :: out_data_t
    character(len=10), allocatable :: hdr(:)
    character(len=8) :: fixed_s(2)
  end type out_data_t
contains
  subroutine show_substr(label, s)
    character(len=*), intent(in) :: label
    character(len=*), intent(in) :: s
    print '(a,i0,a,a,a)', label, len(s), ':[', s, ']'
  end subroutine show_substr

  subroutine patch_substr(s)
    character(len=*), intent(inout) :: s
    s = 'XYZ'
  end subroutine patch_substr
end module m_component_array_substring_actual

program gap_component_array_substring_actual
  use m_component_array_substring_actual
  implicit none
  type(out_data_t) :: d
  integer :: n

  allocate(d%hdr(2))
  d%hdr(1) = 'TimeStamp1'
  d%hdr(2) = 'AlphaBeta2'
  d%fixed_s(1) = 'abcdefgh'
  d%fixed_s(2) = '12345678'
  n = 6

  if (n > 0) then
    call show_substr('alloc_in=', d%hdr(1)(1:min(4, n)))
    call show_substr('alloc_open=', d%hdr(2)(6:))
    call show_substr('lit_in=', 'hello_world'(1:5))
    call patch_substr(d%fixed_s(2)(2:4))
    call patch_substr(d%hdr(1)(5:7))
  end if

  print '(a,a,a)', 'fixed_after=[', d%fixed_s(2), ']'
  print '(a,a,a)', 'alloc_after=[', d%hdr(1), ']'
end program gap_component_array_substring_actual
