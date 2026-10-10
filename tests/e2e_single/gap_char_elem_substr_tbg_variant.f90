! gap_char_elem_substr_tbg_variant — discriminating variant of
! gap_char_elem_substr_tbg.
!
! The gap types a substring-of-element actual (``v(i)(1:n)``, an
! ``HirSubstringRef`` carrying SUBSCRIPTS) as the WHOLE assumed-shape array
! it indexes, so type-bound GENERIC dispatch picks the ARRAY specific
! instead of the SCALAR one gfortran picks.  The fix reads the distinction
! off the reference itself: subscripts ⇒ one element (a scalar substring),
! no subscripts ⇒ the array.
!
! Both references go through ONE generic, so the PROXY fix — make the
! association rule "loose" enough that the scalar specific matches an array
! actual (drop the type/rank comparison, or fall back to the FIRST specific
! when none matches) — still passes the gap and is refused here:
!
!     proxy   : scalar [IJKLM]        | scalar [abcdefgh]     <- wrong
!     gfortran: scalar [IJKLM]        | vector n=3 first=[abcdefgh]
!
! Measured: with ``_params_match`` reduced to an arity comparison the
! conversion still succeeds and the gap test still PASSes, while this
! variant prints ``scalar [abcdefgh]`` where the reference prints
! ``vector n=3 first=[abcdefgh]``.
!
! A rank-1 SECTION actual would discriminate "any HirSubstringRef is an
! element" even more sharply, but no section spelling of a CHARACTER
! generic runs today — an assumed-shape CHARACTER dummy refuses a section
! actual before dispatch, and a section to an assumed-shape/assumed-size
! numeric dummy mis-binds its buffer.  Both are pre-existing and unrelated
! to this gap, so the axis is left out rather than pinned by a case that
! cannot pass.
!
! gfortran: PASS (scalar [IJKLM] / vector n=3 first=[abcdefgh])
! alforce:  PASS with the element-vs-array distinction read off the
!           reference itself; DIFF (wrong specific) for the proxy above.
module gap_char_elem_substr_tbg_variant

  implicit none

  type, public :: core_t
   contains
     procedure :: put_scalar
     procedure :: put_vector
     generic, public :: put => put_scalar, put_vector
  end type core_t

contains

  ! The SCALAR specific — gfortran's choice for a substring.
  subroutine put_scalar(json, val)
    class(core_t), intent(inout) :: json
    character(len=*), intent(in) :: val
    write (*, '(a,a,a)') 'scalar [', val, ']'
  end subroutine put_scalar

  ! The ARRAY specific — gfortran's choice for a whole array.
  subroutine put_vector(json, val)
    class(core_t), intent(inout) :: json
    character(len=*), dimension(:), intent(in) :: val
    write (*, '(a,i0,a,a,a)') 'vector n=', size(val), ' first=[', val(1), ']'
  end subroutine put_vector

  ! Same substring-of-element shape as the gap (must reach put_scalar).
  subroutine substr_elem(json, value, ilen)
    class(core_t), intent(inout) :: json
    character(len=*), dimension(:), intent(in) :: value
    integer, dimension(:), intent(in) :: ilen
    call json%put(value(2)(1:ilen(2)))
  end subroutine substr_elem

  ! A WHOLE CHARACTER ARRAY actual — an array is not its element, so this
  ! must reach put_vector.
  subroutine whole_array(json, value)
    class(core_t), intent(inout) :: json
    character(len=*), dimension(:), intent(in) :: value
    call json%put(value)
  end subroutine whole_array

end module gap_char_elem_substr_tbg_variant

program gap_char_elem_substr_tbg_variant_main

  use gap_char_elem_substr_tbg_variant

  implicit none

  type(core_t) :: json
  character(len=8) :: value(3)
  integer :: ilen(3)

  value(1) = 'abcdefgh'
  value(2) = 'IJKLMNOP'
  value(3) = 'qrstuvwx'
  ilen = [3, 5, 2]

  call substr_elem(json, value, ilen)
  call whole_array(json, value)

  write (*, '(a)') 'PASS: gap_char_elem_substr_tbg_variant'

end program gap_char_elem_substr_tbg_variant_main
