! gap_adjustl_view_receiver_variant.f90 — discriminating variant for
! ADJUSTL on a non-owning / dynamic CHARACTER receiver.
!
! Why this variant exists.  The obvious proxy fix for
! ``gap_adjustl_view_receiver`` is to mirror TRIM(): have the new overloads
! return a VIEW into the receiver's buffer, because TRIM's overload set
! (line 3086) is the template the compiler error messages point at and a view
! is the cheapest thing that compiles:
!
!     // PROXY — TRIM's shape; s = adjustl(s) still compiles
!     inline fstring_view adjustl(const fstring_view& s) {
!         size_t i = 0;
!         while (i < s.len() && s.data()[i] == ' ') i++;
!         return fstring_view(const_cast<char*>(s.data()) + i, s.len() - i);
!     }
!
! TRIM legitimately returns a view because it *drops* the trailing blanks;
! ADJUSTL must return CHARACTER(k, LEN(s)) (F2018 16.9.12) — it KEEPS LEN and
! moves the blanks to the tail, which no window into the receiver can
! express.  The committed case cannot see the difference: ``s = adjustl(s)``
! assigns back into a receiver of the SAME length, and the runtime's
! assignment re-blanks the remainder, so the window's missing tail is
! reconstructed on the way in.
!
! Discriminating axis = LEN of the RESULT.  (The trailing-byte probe used by
! the first draft of this variant does NOT discriminate either: assignment
! re-blanks, and ``==`` space-pads the shorter operand, so both spellings
! pass.)  LEN() is the property the standard fixes and the property a window
! loses — the same distinction TRIM/LEN_TRIM draws.  It is asserted directly
! here, in the Fortran source, so the generated ``f2c::len<...>(adjustl(s))``
! measures exactly the semantic being claimed.
!
! Fortran:  PASS (prints " PASS", exit 0)
! alforce:  PASS with the LEN-preserving overloads; FAIL with the window proxy.
program gap_adjustl_view_receiver_variant
  implicit none
  character(len=:),allocatable :: dyn
  character(len=8)             :: fixed
  integer                      :: nbad

  nbad = 0

  ! (1) assumed-length CHARACTER dummy receiver -> f2c::fstring_view (LEN 8)
  fixed = '   abc'
  call justify_dummy(fixed, nbad)

  ! (2) deferred-length ALLOCATABLE receiver -> f2c::fortran_char (LEN 6)
  dyn = '   abc'
  call justify_alloc(dyn, nbad)

  ! (3) control — fixed-length local -> f2c::fstring<8>; its overload already
  !     returns an fstring<N>, i.e. already preserves LEN.
  fixed = '   abc'
  if (len(adjustl(fixed)) /= 8) nbad = nbad + 1
  fixed = adjustl(fixed)
  if (fixed /= 'abc') nbad = nbad + 1

  if (nbad == 0) then
    print *, 'PASS'
  else
    print *, 'FAIL', nbad
  end if

contains

  subroutine justify_dummy(s, nbad)
    character(len=*),intent(inout) :: s
    integer,intent(inout)          :: nbad
    if (len(adjustl(s)) /= len(s)) nbad = nbad + 1
    s = adjustl(s)
    if (s /= 'abc') nbad = nbad + 1
  end subroutine justify_dummy

  subroutine justify_alloc(s, nbad)
    character(len=:),allocatable,intent(inout) :: s
    integer,intent(inout)                      :: nbad
    if (len(adjustl(s)) /= len(s)) nbad = nbad + 1
    s = adjustl(s)
    if (s /= 'abc') nbad = nbad + 1
  end subroutine justify_alloc

end program gap_adjustl_view_receiver_variant
