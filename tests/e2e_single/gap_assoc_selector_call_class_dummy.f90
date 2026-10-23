! ------------------------------------------------------------------------
! Discriminating variant for the ASSOCIATE-declaration call site.
!
! gap_dg_associate_75 puts the call in an ASSOCIATE selector by way of a
! user-defined OPERATOR, so two hypotheses explain its failure: "a call in
! an ASSOCIATE selector is never ABI-classified" and "a call to a GENERIC
! operator interface is never classified".  This case writes the same
! construct with a PLAIN function call -- no generic, no operator -- and
! asserts the value the construct must produce, so the two are separable.
!
! The selector's value is only observable if the call actually passed the
! two-word descriptor: a call site that hands the object's address instead
! makes the callee read its ``data`` word through a non-descriptor.
! ------------------------------------------------------------------------

! { dg-do run }

module assoc_selector_m
  implicit none

  type :: box_t
    integer :: v = -1
  end type

contains

  ! The dummy is CLASS(box_t), so the call site must pass the tag-carrying
  ! descriptor rather than the object's address.
  integer function box_value(b)
    class(box_t), intent(in) :: b
    box_value = b%v
  end function box_value

end module assoc_selector_m

program assoc_selector
  use assoc_selector_m
  implicit none

  type(box_t) :: b

  b%v = 42

  associate (got => box_value(b))
    if (got /= 42) stop 1
  end associate

end program assoc_selector
