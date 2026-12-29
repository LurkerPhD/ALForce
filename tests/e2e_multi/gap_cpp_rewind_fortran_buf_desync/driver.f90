! gap_cpp_rewind_fortran_buf_desync
!
! Mixed-build gap extracted from OpenFAST SeaState (WaveComp_ReadFile):
!   driver.f90   (native Fortran) opens a formatted file with ACTION='READ',
!                reads the first line (filling libgfortran's read buffer so the
!                shared kernel fd offset reaches EOF), calls DO_REWIND(u), and
!                then re-reads the file with native Fortran READ statements.
!   rewinder.f90 (converted to C++) executes REWIND(u).
!
! Root cause: f2c::rewind -> UnitManager::rewind_unit -> delegate_rewind()
! calls _gfortran_st_rewind(&fpp), which rewinds libgfortran's in-memory read
! buffer back to offset 0 without lseek'ing the fd (leaving libgfortran
! believing the kernel fd offset is still at EOF), and THEN calls rewind(fp)
! on the dup()'d FILE*, which issues lseek(fd, 0, SEEK_SET) behind
! libgfortran's back.  When subsequent native Fortran READs reach the end of
! libgfortran's cached buffer, libgfortran calls read(fd, ...) expecting EOF
! (0 bytes) and instead reads the entire file a second time from byte 0:
!   - Case 1 (no trailing newline on last line, matching example.Comp):
!     the start of the file ("Example header...") is concatenated onto the
!     last number ("4.0"), causing list-directed READ to fail with IOS > 0.
!   - Case 2 (normal trailing newline, reading until EOF):
!     the file is read twice (6 lines instead of 3).
      PROGRAM MAIN
      IMPLICIT NONE
      INTEGER, PARAMETER :: U1 = 17, U2 = 18
      CHARACTER(LEN=1), PARAMETER :: LF = ACHAR(10)
      CHARACTER(LEN=64) :: LINE
      REAL :: ROW(2)
      INTEGER :: IOS, IOS1, IOS2, I, NLINES
      CHARACTER(LEN=*), PARAMETER :: F1 = 'gap_cpp_rewind_no_nl.dat'
      CHARACTER(LEN=*), PARAMETER :: F2 = 'gap_cpp_rewind_with_nl.dat'

      ! Case 1: file with no trailing newline on the last line
      OPEN(U1, FILE=F1, ACCESS='STREAM', FORM='UNFORMATTED',            &
     &     STATUS='REPLACE')
      WRITE(U1) 'Example header'//LF//'1.0,2.0'//LF//'3.0,4.0'
      CLOSE(U1)

      OPEN(U1, FILE=F1, STATUS='OLD', ACTION='READ')
      ! First C++ REWIND adopts U1 into UnitManager (like GetFileLength).
      CALL DO_REWIND(U1)
      ! Native Fortran READ fills libgfortran's read buffer (kernel fd -> EOF).
      READ(U1, '(A)', IOSTAT=IOS) LINE
      ! Second C++ REWIND hits delegate_rewind on already-adopted U1:
      ! _gfortran_st_rewind rewinds libgfortran's buffer without lseek,
      ! then rewind(fp) lseeks the shared fd back to 0 behind libgfortran.
      CALL DO_REWIND(U1)
      READ(U1, '(A)', IOSTAT=IOS) LINE
      ROW = -1.0
      READ(U1, *, IOSTAT=IOS1) ROW(1), ROW(2)
      READ(U1, *, IOSTAT=IOS2) ROW(1), ROW(2)
      CLOSE(U1)

      OPEN(U1, FILE=F1, STATUS='OLD')
      CLOSE(U1, STATUS='DELETE')

      IF (IOS1 == 0 .AND. IOS2 == 0) THEN
         WRITE(*, '(A,F4.1,A,F4.1)') 'CASE1 OK: ', ROW(1), ',', ROW(2)
      ELSE
         WRITE(*, '(A,I0,A,I0)') 'CASE1 FAIL: IOS1=', IOS1,             &
     &                           ' IOS2=', IOS2
      END IF

      ! Case 2: normal formatted file with trailing newline, read to EOF
      OPEN(U2, FILE=F2, STATUS='REPLACE')
      WRITE(U2, '(A)') 'LINE1'
      WRITE(U2, '(A)') 'LINE2'
      WRITE(U2, '(A)') 'LINE3'
      CLOSE(U2)

      OPEN(U2, FILE=F2, STATUS='OLD', ACTION='READ')
      CALL DO_REWIND(U2)
      READ(U2, '(A)', IOSTAT=IOS) LINE
      CALL DO_REWIND(U2)
      NLINES = 0
      DO I = 1, 10
         READ(U2, '(A)', IOSTAT=IOS) LINE
         IF (IOS /= 0) EXIT
         NLINES = NLINES + 1
      END DO
      CLOSE(U2)

      OPEN(U2, FILE=F2, STATUS='OLD')
      CLOSE(U2, STATUS='DELETE')

      WRITE(*, '(A,I0)') 'CASE2 NLINES=', NLINES

      IF (IOS1 == 0 .AND. IOS2 == 0 .AND. NLINES == 3) THEN
         WRITE(*, '(A)') 'RESULT: PASS'
      ELSE
         WRITE(*, '(A)') 'RESULT: FAIL'
      END IF
      END PROGRAM MAIN
