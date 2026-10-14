! gap_standard_intrinsics_move_alloc_iostat_ieee — four STANDARD intrinsics
! were lowered as external Fortran procedures, so the generated C++ called
! `move_alloc_` / `is_iostat_end_` / `is_iostat_eor_` / `ieee_is_finite_`,
! symbols that exist neither in the corpus nor in the runtime, and every
! translation unit of the 016-json-fortran all-C++ build failed to LINK
! (24 `collect2: error: ld returned 1 exit status`), even though it compiled.
!
! The contrast is inside one generated line of that corpus
! (json_string_utilities.cpp): `ieee_is_nan` lowered to `f2c::ieee_is_nan`
! while `ieee_is_finite` beside it fell through as an external call.  So the
! root cause is the Fortran->C++ intrinsic authority: these four standard
! names were absent from src/intrinsics.py FORTRAN_INTRINSIC_TO_C, and that
! table (with INTRINSIC_NAMES / BUILTIN_ARG_STRATEGY) is the single place
! that decides "intrinsic" vs "user procedure call".
!
! All four are standard, none is an extension:
!   * MOVE_ALLOC(FROM, TO)      F2018 16.9.137 — intrinsic SUBROUTINE.
!   * IS_IOSTAT_END(I)          F2018 16.9.98  — ISO_FORTRAN_ENV.
!   * IS_IOSTAT_EOR(I)          F2018 16.9.99  — ISO_FORTRAN_ENV.
!   * IEEE_IS_FINITE(X)         F2018 16.11.8  — IEEE_ARITHMETIC.
!
! Source: 016-json-fortran SRC/{json_value_module,json_file_module,
! json_string_utilities}.F90; 017-toml-f src/tomlf/de/lexer.f90 and
! src/tomlf/utils/io.f90 (IS_IOSTAT_END/EOR).
!
! Fortran:  PASS
! alforce:  FAIL (link: undefined reference to `move_alloc_',
!           `is_iostat_end_', `is_iostat_eor_', `ieee_is_finite_')
!
! The self-check asserts the semantics the standard fixes for each one:
! MOVE_ALLOC transfers the allocation and its bounds/CHARACTER length and
! leaves the source unallocated; the two IOSTAT inquiries accept the
! processor's own IOSTAT_END/IOSTAT_EOR values; IEEE_IS_FINITE is true for a
! finite value and false for an infinity.
program gap_standard_intrinsics_move_alloc_iostat_ieee
  use, intrinsic :: iso_fortran_env, only: iostat_end, iostat_eor
  use, intrinsic :: ieee_arithmetic, only: ieee_is_finite, ieee_value, &
                                           ieee_positive_inf
  implicit none
  real :: r, inf
  integer :: ios, nbad
  character(len=20) :: rec
  real, allocatable :: x(:), y(:)
  character(:), allocatable :: a, b

  nbad = 0

  r = 1.0
  inf = ieee_value(r, ieee_positive_inf)
  print *, 'ieee_is_finite(1.0)  =', ieee_is_finite(r)
  print *, 'ieee_is_finite(inf)  =', ieee_is_finite(inf)
  if (.not. ieee_is_finite(r))   nbad = nbad + 1
  if (ieee_is_finite(inf))       nbad = nbad + 1

  open(unit=10, status='scratch')
  write(10,'(A)') 'hello'
  rewind(10)
  read(10,'(A)',iostat=ios) rec
  read(10,'(A)',iostat=ios) rec
  print *, 'is_iostat_end(eof)   =', is_iostat_end(ios)
  print *, 'is_iostat_eor(eof)   =', is_iostat_eor(ios)
  if (.not. is_iostat_end(ios))  nbad = nbad + 1
  if (is_iostat_eor(ios))        nbad = nbad + 1
  close(10)

  ! The processor's own IOSTAT_EOR / IOSTAT_END values must be recognized.
  ios = iostat_eor
  print *, 'is_iostat_eor(iostat_eor constant) =', is_iostat_eor(ios)
  ios = iostat_end
  print *, 'is_iostat_end(iostat_end constant) =', is_iostat_end(ios)
  ios = 0
  print *, 'is_iostat_end(0)     =', is_iostat_end(ios)
  ios = iostat_eor
  if (.not. is_iostat_eor(ios))  nbad = nbad + 1
  ios = iostat_end
  if (.not. is_iostat_end(ios))  nbad = nbad + 1
  ios = 0
  if (is_iostat_end(ios))        nbad = nbad + 1
  if (is_iostat_eor(ios))        nbad = nbad + 1

  ! MOVE_ALLOC of a real array: the target takes the source's allocation and
  ! bounds, the source is left unallocated.
  allocate(x(3)); x = [1.0, 2.0, 3.0]
  allocate(y(5)); y = -1.0
  call move_alloc(x, y)
  print *, 'after move_alloc: allocated(x) =', allocated(x)
  print *, 'after move_alloc: y =', y, ' size(y) =', size(y)
  if (allocated(x))              nbad = nbad + 1
  if (.not. allocated(y))        nbad = nbad + 1
  if (size(y) /= 3)              nbad = nbad + 1
  if (any(y /= [1.0, 2.0, 3.0])) nbad = nbad + 1

  ! MOVE_ALLOC of an allocatable CHARACTER: the target keeps the source's
  ! LENGTH as well as its value, and the source is left unallocated.
  allocate(character(len=4) :: a); a = 'abcd'
  allocate(character(len=2) :: b); b = 'zz'
  call move_alloc(a, b)
  print *, 'after move_alloc: allocated(a) =', allocated(a)
  print *, 'after move_alloc: b =', b, ' len(b) =', len(b)
  if (allocated(a))              nbad = nbad + 1
  if (.not. allocated(b))        nbad = nbad + 1
  if (len(b) /= 4)               nbad = nbad + 1
  if (b /= 'abcd')               nbad = nbad + 1

  if (nbad == 0) then
    print *, 'PASS'
  else
    print *, 'FAIL', nbad
  end if
end program gap_standard_intrinsics_move_alloc_iostat_ieee
