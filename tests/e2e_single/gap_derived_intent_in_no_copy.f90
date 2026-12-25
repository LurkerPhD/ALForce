! A derived-type actual bound to an INTENT(IN) dummy is associated with the
! dummy by reference (F2018 15.5.2.4); it is never copied.
!
! Provenance: tblite's toml-f lexer (benchmark/028-tblite,
! build/_deps/toml-f-src/src/tomlf/de/lexer.f90) calls the elemental
! ``peek(lexer, pos)`` once per scanned character with a ``type(toml_lexer)``
! actual that owns the source text and every token read so far.  The
! generated C++ deep-copied the whole lexer on every call and never released
! the copy's allocatable components: tblite-tester xtb-param grew to 30 GiB and
! was killed by systemd-oomd, where the Fortran reference peaks at 17 MiB.
!
! Each scenario repeats one call shape with a ~100 KB object and reports
! whether resident memory stayed flat.  Both scenarios print the same text
! under a correct translation and under the Fortran compiler.
module holder_mod
  implicit none
  integer, parameter :: nbuf = 25000
  type :: holder_t
    integer, allocatable :: buf(:)
    character(:), allocatable :: text
  end type holder_t
contains
  elemental integer function peek_val(h, idx)
    type(holder_t), intent(in) :: h
    integer, intent(in) :: idx
    peek_val = h%buf(idx)
  end function peek_val

  elemental logical function match_val(h, idx, tgt)
    type(holder_t), intent(in) :: h
    integer, intent(in) :: idx, tgt
    match_val = peek_val(h, idx) == tgt
  end function match_val

  logical function match_any(h, idxs, tgts)
    type(holder_t), intent(in) :: h
    integer, intent(in) :: idxs(:), tgts(:)
    match_any = any(match_val(h, idxs, tgts))
  end function match_any

  integer function rss_kb()
    integer :: u, ios
    character(256) :: line
    rss_kb = -1
    open(newunit=u, file='/proc/self/status', status='old', action='read', iostat=ios)
    if (ios /= 0) return
    do
      read(u, '(A)', iostat=ios) line
      if (ios /= 0) exit
      if (line(1:6) == 'VmRSS:') then
        read(line(7:), *) rss_kb
        exit
      end if
    end do
    close(u)
  end function rss_kb

  subroutine verdict(name, before, after, ok)
    character(*), intent(in) :: name
    integer, intent(in) :: before, after
    logical, intent(in) :: ok
    ! 3000 iterations x ~100 KB = ~300 MB if every call copies and leaks one object.
    if (.not. ok) then
      print '(A,A)', name, ': WRONG VALUE'
    else if (before < 0) then
      print '(A,A)', name, ': NO MEASUREMENT'
    else if (after - before > 50000) then
      print '(A,A)', name, ': LEAK'
    else
      print '(A,A)', name, ': flat'
    end if
  end subroutine verdict
end module holder_mod

program gap_derived_intent_in_no_copy
  use holder_mod
  implicit none
  integer, parameter :: iters = 3000
  type(holder_t) :: h
  integer :: i, before, after
  logical :: ok, hit

  allocate(h%buf(nbuf))
  h%buf = 7
  h%text = "abc"

  ! 1. elemental function called with a scalar actual
  ok = .true.
  hit = match_val(h, 1, 7)
  before = rss_kb()
  do i = 1, iters
    hit = match_val(h, 1, 7)
    if (.not. hit) ok = .false.
  end do
  after = rss_kb()
  call verdict('scalar elemental', before, after, ok)

  ! 2. elemental function called with array actuals
  ok = .true.
  hit = match_any(h, [1, 2, 3], [7, 7, 7])
  before = rss_kb()
  do i = 1, iters
    hit = match_any(h, [1, 2, 3], [0, 0, 7])
    if (.not. hit) ok = .false.
  end do
  after = rss_kb()
  call verdict('array elemental', before, after, ok)
end program gap_derived_intent_in_no_copy
