! ------------------------------------------------------------------------
! W2-M2 Valid-Combination I/O State-Machine Orthogonal Matrix (R2 + R3).
!
! Exercises valid Fortran 2018 combinations across:
!   - SEQUENTIAL x FORMATTED (fast-append IOSTAT, non-advancing READ +
!     INQUIRE(SIZE=) + continued READ [R3], non-advancing READ + REWIND /
!     BACKSPACE / advancing READ, ADVANCE='NO' WRITE + Tn + literal +
!     reposition, WRITE -> INQUIRE(SIZE=) -> WRITE)
!   - SEQUENTIAL x UNFORMATTED (multi-record write + INQUIRE(SIZE=) +
!     BACKSPACE + ENDFILE + REWIND + READ)
!   - STREAM x FORMATTED (write + INQUIRE(POS=/SIZE=) + rewind +
!     non-advancing READ + INQUIRE(SIZE=) + continued READ [R3])
!   - STREAM x UNFORMATTED (write + INQUIRE(POS=/SIZE=) + POS= patch +
!     POS= random read)
!
! N/A combinations (STREAM+BACKSPACE, STREAM+ENDFILE, UNFORMATTED+ADVANCE='NO')
! are explicitly excluded by the 4-class manifest in
! tests/runtime/test_m2_io_state_matrix.cpp.
! ------------------------------------------------------------------------
program m2_io_state_matrix
  implicit none
  integer :: u, ios, ios1, ios2, ios3, sz, pos
  integer(4) :: v1, v2, v3, r1, r2, r3
  character(len=2) :: c1, c2, c3
  character(len=20) :: line

  ! 1. SEQUENTIAL x FORMATTED: R3 non-advancing READ -> INQUIRE(SIZE=) -> continued READ
  u = 41
  open(u, status='scratch', form='formatted', access='sequential')
  ios1 = 99; write(u, '(A)', iostat=ios1) 'ABCDEFGH'
  ios2 = 99; write(u, '(A)', iostat=ios2) '12345678'
  inquire(unit=u, size=sz)
  ios3 = 99; write(u, '(A)', iostat=ios3) 'ZZZZZZZZ'
  write(*, '(A,I0,1X,I0,1X,I0,1X,I0)') 'SF_W: ', ios1, ios2, ios3, sz

  rewind(u)
  c1 = ''; c2 = ''; c3 = ''
  read(u, '(A2)', advance='no', iostat=ios1) c1
  inquire(unit=u, size=sz)
  read(u, '(A2)', advance='no', iostat=ios2) c2
  read(u, '(A2)', iostat=ios3) c3
  write(*, '(A,A,1X,I0,1X,A,1X,A,1X,I0,1X,I0,1X,I0)') &
      'SF_R3: ', c1, sz, c2, c3, ios1, ios2, ios3

  ! Next non-advancing READ must start on record 2 ("12")
  c1 = ''
  read(u, '(A2)', advance='no', iostat=ios) c1
  rewind(u)
  c2 = ''
  read(u, '(A2)', advance='no', iostat=ios) c2
  backspace(u)
  c3 = ''
  read(u, '(A2)', advance='no', iostat=ios) c3
  write(*, '(A,A,1X,A,1X,A)') 'SF_REP: ', c1, c2, c3
  close(u)

  ! 2. SEQUENTIAL x UNFORMATTED: write -> INQUIRE(SIZE=) -> BACKSPACE -> ENDFILE
  u = 42
  open(u, status='scratch', form='unformatted', access='sequential')
  v1 = 10_4; v2 = 20_4; v3 = 30_4
  write(u) v1
  write(u) v2
  write(u) v3
  inquire(unit=u, size=sz)
  backspace(u)
  r3 = -1_4
  read(u, iostat=ios) r3
  rewind(u)
  r1 = -1_4
  read(u, iostat=ios1) r1
  endfile(u)
  rewind(u)
  r2 = -1_4
  read(u, iostat=ios1) r2
  read(u, iostat=ios2) r1
  write(*, '(A,I0,1X,I0,1X,I0,1X,I0,1X,L1)') 'SU: ', sz, r3, r2, ios1, (ios2 < 0)
  close(u)

  ! 3. STREAM x FORMATTED: write -> INQUIRE(POS=/SIZE=) -> R3 nonadv READ -> INQUIRE(SIZE=) -> READ
  u = 43
  open(u, status='scratch', form='formatted', access='stream')
  write(u, '(A)') 'QRSTUVWX'
  inquire(unit=u, pos=pos, size=sz)
  rewind(u)
  c1 = ''; c2 = ''; c3 = ''
  read(u, '(A2)', advance='no', iostat=ios1) c1
  inquire(unit=u, size=sz)
  read(u, '(A2)', advance='no', iostat=ios2) c2
  read(u, '(A2)', iostat=ios3) c3
  write(*, '(A,I0,1X,I0,1X,A,1X,A,1X,A)') 'STF: ', pos, sz, c1, c2, c3
  close(u)

  ! 4. STREAM x UNFORMATTED: write -> INQUIRE(POS=/SIZE=) -> POS= patch -> POS= read
  u = 44
  open(u, status='scratch', form='unformatted', access='stream')
  v1 = 11_4; v2 = 22_4; v3 = 33_4
  write(u) v1
  inquire(unit=u, pos=pos, size=sz)
  write(u) v2
  write(u) v3
  write(u, pos=pos) 99_4
  r1 = -1_4; r2 = -1_4; r3 = -1_4
  read(u, pos=1, iostat=ios1) r1
  read(u, iostat=ios2) r2
  read(u, iostat=ios3) r3
  write(*, '(A,I0,1X,I0,1X,I0,1X,I0,1X,I0)') 'STU: ', pos, sz, r1, r2, r3
  close(u)

  ! 5. ADVANCE='NO' WRITE with Tn + advancing continuation
  u = 45
  open(u, status='scratch', form='formatted', access='sequential')
  write(u, '(A,T1,A)', advance='no') 'xxxxxxxxx', 'abc'
  write(u, '(A)') 'def'
  rewind(u)
  line = ''
  read(u, '(A)', iostat=ios) line
  write(*, '(A,I0,1X,A)') 'TN: ', ios, trim(line)
  close(u)
end program m2_io_state_matrix
