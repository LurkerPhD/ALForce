! gap_trim_incomplete_overloads_variant.f90 — the discriminating variant for
! gap_trim_incomplete_overloads.
!
! The parent case fixes TRIM of ``std::string`` and of the two proxy owners
! the json-fortran baseline log prints (``substr_proxy<fstring_view>``,
! ``substr_proxy<fstring_dyn>``).  This variant pins the two properties the
! parent case cannot see, and which a fix that merely satisfies the log
! leaves open:
!
! AXIS 1 — WHICH proxy owners reach TRIM.  A section is a
!   ``substr_proxy<S>`` over whatever owns the characters, and the pipeline
!   produces four owners, not two.  Neither of the two below appears in the
!   json-fortran log:
!
!     * a section of a FIXED-LENGTH local  -> substr_proxy<fstring<10>>
!     * a section of an ALLOCATABLE        -> substr_proxy<fortran_char>
!
!   (Measured while writing this variant: enumerating the log's two
!   spellings by hand does NOT break here, because ``substr_proxy`` carries
!   an ``operator std::string`` and therefore binds the ``std::string``
!   overload.  The value of these two cases is that they exercise that
!   conversion route for owners the parent case never instantiates — a
!   change that made the conversion explicit, or that keyed TRIM on a
!   concrete owner, would strand exactly the windows asserted here.)
!
! AXIS 2 — the VALUE of a section is its WINDOW, never its owner.  The two
!   owners below continue with non-blank characters AFTER every window
!   (``'ab    xyzw'``), so a "fix" that reaches the characters by handing the
!   OWNER to TRIM instead of the section — e.g. a lowering-side rewrite that
!   emits ``trim(fixed)`` for ``trim(fixed(1:5))`` — reads 'x' at position 7
!   and yields ``'ab    xyzw'`` where Fortran yields ``'ab'``.  The window
!   cases below fail on that rewrite; the parent case (whose window runs to
!   the end of its buffer) does not.
!
! Fortran:  PASS (prints " PASS", exit 0)
! pre-fix:  FAIL (BUILD_FAIL — no overload for either proxy owner)
program gap_trim_incomplete_overloads_variant
  implicit none
  character(len=:), allocatable :: alloc_str
  character(len=10)             :: fixed
  integer                       :: nbad

  nbad = 0

  ! The owner's bytes 7..10 are 'xyzw' — never part of any window below.
  fixed = 'ab    xyzw'

  ! (1) section of a fixed-length local: substr_proxy<fstring<10>>.
  !     Window 1:5 is 'ab   '; the owner's byte 7 is 'x'.
  if (trim(fixed(1:5)) /= 'ab') nbad = nbad + 1

  ! (2) a window that is ALL blanks trims to a zero-length value, even
  !     though the owner has non-blank characters further along.
  if (len_trim(trim(fixed(3:6))) /= 0) nbad = nbad + 1

  ! (3) section of an allocatable: substr_proxy<fortran_char>.
  allocate(character(len=10) :: alloc_str)
  alloc_str = 'cd    qrst'
  if (trim(alloc_str(1:5)) /= 'cd') nbad = nbad + 1
  if (len_trim(trim(alloc_str(3:6))) /= 0) nbad = nbad + 1

  ! (4) the same window through an ASSUMED-LENGTH dummy: substr_proxy<fstring_view>
  !     with the owner's non-blank tail, so the window rule is asserted on the
  !     owner the parent case does have — with bytes past the window.
  call check_view(fixed, nbad)

  if (nbad == 0) then
    print *, 'PASS'
  else
    print *, 'FAIL', nbad
  end if

contains

  subroutine check_view(str, nbad)
    character(len=*), intent(in)    :: str
    integer,          intent(inout) :: nbad
    if (trim(str(1:5)) /= 'ab') nbad = nbad + 1
    if (len_trim(trim(str(3:6))) /= 0) nbad = nbad + 1
  end subroutine check_view

end program gap_trim_incomplete_overloads_variant
