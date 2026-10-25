! ------------------------------------------------------------------------
! Distinguishing variant for the CHARACTER array-pointer cluster.
!
! Two hypotheses can explain "ptr_array<fstring<N>> cannot alias a raw
! character buffer": (a) the POINTER's element length is a runtime value and
! the container must record it, or (b) merely passing a CHARACTER array to a
! CHARACTER array dummy is broken.  This case separates them: the pointer is
! DEFERRED-length (case a) and the target is a fixed-length CHARACTER array
! reached through an assumed-length dummy, and it WRITES through the
! association, so a copy would be visible as a wrong value.
! ------------------------------------------------------------------------
module m
contains
  subroutine assoc(p, x)
    character(*), target  :: x(:)
    character(:), pointer :: p(:)
    p => x
    p(2)(1:1) = 'Q'
  end subroutine
end module

program variant
  use m
  character(len=3), target :: a(3)
  character(:), pointer    :: q(:)
  a = [character(len=3) :: 'abc', 'def', 'ghi']
  call assoc(q, a)
  if (a(2) /= 'Qef') stop 1
  if (len(q) /= 3) stop 2
  if (any(q /= a)) stop 3
  if (loc(a) /= loc(q)) stop 4
end program
