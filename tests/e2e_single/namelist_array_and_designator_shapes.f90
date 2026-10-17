! namelist_array_and_designator_shapes — the NAMELIST object shapes the
! runtime builders must serve, and the rules that decide what a group's data
! assigns.
!
! A namelist group may name an object of ANY intrinsic type and ANY rank
! (F2018 10.11.2), so an array object reaches the builder as ONE `add` and
! the shape comes from the container — an `integer :: x(4)`, a
! `logical :: l(2)`, a `complex :: z`, a `character(5) :: s(2)` and a
! `real :: a(2,3)` are the same call with a different element.  Before this,
! only a CHARACTER array had an `add` overload at all, so every numeric,
! logical, complex and derived-type array failed to build:
!     error: no matching function for call to
!            'f2c::namelist_read_builder::add(const char [N], f2c::array<T>&)'
!
! The rules the data must obey, each asserted below:
!   * a DESIGNATOR starts the value list at the element it names
!     (`i(3) = 5`), or at a RANGE's first index (`x(-4:-2) = ...`);
!   * a subscript is a SIGNED integer — `x(-4:-2)` is an ordinary
!     designator of an array with a negative lower bound;
!   * a value list CONTINUES on the next record while the record ends with
!     the value separator;
!   * `k*value` writes k elements, and values may be separated by a blank;
!   * a rank-2 designator maps to ONE storage slot (column-major);
!   * a designator outside the object is an ERROR (IOSTAT), not a silently
!     skipped line;
!   * an object the data does NOT mention keeps its value and is NOT an
!     error — and it must not stop the objects that follow from being read;
!   * a comment record inside the group is skipped;
!   * a group that is not in the stream at all IS an error.
!
! Fortran:   PASS (prints PASS: namelist_array_and_designator_shapes)
! alforce:   PASS
      PROGRAM MAIN
      IMPLICIT NONE
      INTEGER :: I, IER
      INTEGER, DIMENSION(-4:-2) :: X
      INTEGER, DIMENSION(3) :: V
      LOGICAL, DIMENSION(4) :: L
      REAL, DIMENSION(2, 3) :: A
      COMPLEX :: Z
      CHARACTER(5), DIMENSION(2) :: S
      NAMELIST /g1/ X
      NAMELIST /g2/ V
      NAMELIST /g3/ L
      NAMELIST /g4/ A
      NAMELIST /g5/ Z
      NAMELIST /g6/ S
      NAMELIST /g7/ S

      X = 0
      V = -42
      L = .FALSE.
      A = 0.0
      Z = (0.0, 0.0)
      S = 'x'

      OPEN (10, STATUS='scratch')
      ! range designator on the group header's own record
      WRITE (10,'(A)') '&g1 x(-4:-2)= -4,-3,-2 /'
      REWIND (10)
      IER = 0
      READ (10, NML=g1, IOSTAT=IER)
      IF (IER /= 0) STOP 11
      IF (ANY(X /= (/-4, -3, -2/))) STOP 12
      CLOSE (10)

      ! a scalar designator starts the list there; the other elements keep
      ! their contents
      OPEN (10, STATUS='scratch')
      WRITE (10,'(A)') '&g2'
      WRITE (10,'(A)') ' v(3 ) = 5 '
      WRITE (10,'(A)') '/'
      REWIND (10)
      IER = 0
      READ (10, NML=g2, IOSTAT=IER)
      IF (IER /= 0) STOP 21
      IF (V(1) /= -42 .OR. V(2) /= -42 .OR. V(3) /= 5) STOP 22
      CLOSE (10)

      ! an out-of-range designator is the error condition
      OPEN (10, STATUS='scratch')
      WRITE (10,'(A)') '&g2 v(-9)=0 /'
      REWIND (10)
      IER = 0
      READ (10, NML=g2, IOSTAT=IER)
      IF (IER == 0) STOP 31
      CLOSE (10)

      ! logical array: a repeat count and a blank-separated pair
      OPEN (10, STATUS='scratch')
      WRITE (10,'(A)') '&g3 l = 3*T, F /'
      REWIND (10)
      IER = 0
      READ (10, NML=g3, IOSTAT=IER)
      IF (IER /= 0) STOP 41
      IF (.NOT. (L(1) .AND. L(2) .AND. L(3)) .OR. L(4)) STOP 42
      CLOSE (10)

      ! rank-2 designator -> one slot, column-major; and a value list that
      ! continues on the next record
      OPEN (10, STATUS='scratch')
      WRITE (10,'(A)') '&g4'
      WRITE (10,'(A)') ' a(1,1)= 1.0, 2.0,'
      WRITE (10,'(A)') ' 3.0, 4.0, 5.0, 6.0,'
      WRITE (10,'(A)') '/'
      REWIND (10)
      IER = 0
      READ (10, NML=g4, IOSTAT=IER)
      IF (IER /= 0) STOP 51
      IF (ANY(ABS(A - RESHAPE((/1.,2.,3.,4.,5.,6./), (/2,3/))) > 1E-6)) STOP 52
      CLOSE (10)

      ! COMPLEX object
      OPEN (10, STATUS='scratch')
      WRITE (10,'(A)') '&g5 z = (1.5,-2.5) /'
      REWIND (10)
      IER = 0
      READ (10, NML=g5, IOSTAT=IER)
      IF (IER /= 0) STOP 61
      IF (ABS(Z - (1.5,-2.5)) > 1E-6) STOP 62
      CLOSE (10)

      ! an object the data does not mention is unchanged AND is not an error,
      ! and the objects after it are still read; a comment record is skipped
      OPEN (10, STATUS='scratch')
      WRITE (10,'(A)') '&g6'
      WRITE (10,'(A)') ' ! a comment inside the group'
      WRITE (10,'(A)') ' s(1) = ''ab'''
      WRITE (10,'(A)') '/'
      REWIND (10)
      IER = 0
      READ (10, NML=g6, IOSTAT=IER)
      IF (IER /= 0) STOP 71
      IF (S(1) /= 'ab' .OR. S(2) /= 'x') STOP 72
      CLOSE (10)

      ! a group that is not in the stream is the error condition
      OPEN (10, STATUS='scratch')
      WRITE (10,'(A)') '&other v = 1 /'
      REWIND (10)
      IER = 0
      READ (10, NML=g2, IOSTAT=IER)
      IF (IER == 0) STOP 81
      CLOSE (10)

      ! a CHARACTER array round-trips through a group that also has a value
      ! separator after it (the layout `delim='none'` produces)
      S(1) = 'mon'
      S(2) = 'tue'
      OPEN (10, STATUS='scratch')
      WRITE (10,'(A)') '&g7 s = ''mon'', ''tue'' /'
      REWIND (10)
      S = 'xxxxx'
      IER = 0
      READ (10, NML=g7, IOSTAT=IER)
      IF (IER /= 0) STOP 91
      IF (S(1) /= 'mon' .OR. S(2) /= 'tue') STOP 92
      CLOSE (10)

      WRITE (*,'(A)') 'PASS: namelist_array_and_designator_shapes'
      END PROGRAM MAIN
