! gap_type_bound_defined_assign_to_char — a DEFINED ASSIGNMENT declared as a
! TYPE-BOUND generic must resolve to its specific procedure.
!
! Shape taken from benchmark/016-json-fortran (json_file_module.F90):
!   generic,public :: assignment(=) => assign_json_file, &
!                                      assign_json_file_to_string, ...
!   procedure,pass(me) :: assign_json_file_to_string
!   subroutine assign_json_file_to_string(str,me)
!     character(kind=CK,len=:),allocatable,intent(out) :: str
!     class(json_file),intent(in) :: me
! and the reference jf_test_41.F90:95 ``str = f3`` (str a deferred-length
! allocatable CHARACTER, f3 a json_file).
!
! The corpus declares NO module-level ``INTERFACE ASSIGNMENT(=)`` — the
! defined assignment exists only as a binding OF THE TYPE (F2018 R450).  This
! case keeps both spellings side by side so the discriminant is explicit:
!
!   CONTROL arm  module-level ``interface assignment(=)`` + ``module
!                procedure`` — the declaration alforce already resolves.
!   RED arm      the SAME defined assignment as a type-bound generic.
!
! "Defined assignment to a CHARACTER" alone therefore cannot be what fails:
! the control must keep passing while the type-bound arm fails.
!
! The RED arm binds the whole type-bound generic to TWO specifics and lists
! the INTEGER one first, so the answer must come from the actual arguments'
! types (F2018 15.5.2.4) and never from the binding list's order — ``s = gb``
! must reach the CHARACTER specific and ``n = gb`` the INTEGER one.
!
! Fortran:   PASS (compiles & runs; prints OK)
! alforce:   FAIL — the assignment stays a raw ``str = gb`` in the C++, which
!            does not compile ("no match for 'operator=' (operand types are
!            'f2c::fortran_char' and 'gen_box')").

module gap_tb_assign_ctl_mod
  implicit none

  type :: ctl_box
    character(len=:), allocatable :: text
  end type ctl_box

  ! CONTROL: the module-level spelling of the same defined assignment.
  interface assignment(=)
    module procedure ctl_box_to_char
  end interface

contains

  subroutine ctl_box_to_char(str, b)
    character(len=:), allocatable, intent(out) :: str
    type(ctl_box), intent(in) :: b
    str = 'ctl:'//b%text
  end subroutine ctl_box_to_char

end module gap_tb_assign_ctl_mod


module gap_tb_assign_gen_mod
  implicit none

  type :: gen_box
    character(len=:), allocatable :: text
  contains
    ! The passed-object dummy is the SECOND one (``pass(me)``), which is how
    ! the corpus declares it — the object is the assignment's right-hand side.
    procedure, pass(me) :: gen_box_to_char
    procedure, pass(me) :: gen_box_to_len
    generic, public :: assignment(=) => gen_box_to_len, gen_box_to_char
  end type gen_box

contains

  subroutine gen_box_to_char(str, me)
    character(len=:), allocatable, intent(out) :: str
    class(gen_box), intent(in) :: me
    str = 'gen:'//me%text
  end subroutine gen_box_to_char

  subroutine gen_box_to_len(n, me)
    integer, intent(out) :: n
    class(gen_box), intent(in) :: me
    n = len(me%text)
  end subroutine gen_box_to_len

end module gap_tb_assign_gen_mod


program gap_type_bound_defined_assign_to_char
  use gap_tb_assign_ctl_mod
  use gap_tb_assign_gen_mod
  implicit none

  type(ctl_box) :: cb
  type(gen_box) :: gb
  character(len=:), allocatable :: s
  integer :: n

  ! CONTROL arm: module-level INTERFACE ASSIGNMENT(=) to a CHARACTER.
  cb%text = 'abc'
  s = cb
  print '(A)', 'control:['//s//']'
  if (s /= 'ctl:abc') stop 1

  ! RED arm: the same construct, bound as a type-bound generic (R450).
  gb%text = 'abc'
  s = gb
  print '(A)', 'type-bound:['//s//']'
  if (s /= 'gen:abc') stop 1

  ! The specific is picked by the actual arguments' types, not by the order
  ! the generic lists them in.
  n = gb
  print '(A,I0)', 'len=', n
  if (n /= 3) stop 1

  print '(A)', 'OK'
end program gap_type_bound_defined_assign_to_char
