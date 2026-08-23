! gap_unf_write_charstar_arg.f90 — Source: benchmarks/MYSTRAN/Source/LK1/L1A-BD/BD_TEMP.f90
! EDD cycle: BD_TEMP (MYSTRAN bisect seq 59)  Failure: DIFF — 31 thermal
!            benchmark decks FAIL (21 diffs each; e.g. SB-HEXA08-...-CANT-AR1,
!            "S30 shell orthotropic thermal expansion")
!
! Root cause (confirmed by byte-level experiment):
!   BD_TEMP does
!       SUBROUTINE BD_TEMP ( CARD, ... )     ! CARD is CHARACTER(LEN=*)
!       ...
!       WRITE(L1K) CARD
!   deepf2c lowers the WRITE to
!       f2c::write(l1k).unformatted(), card;
!   where card is a fstring_view (the CHARACTER*(*) dummy).  In
!   src/runtime/write.h the unformatted operator,(T) path falls into the
!   final else branch and writes _unf_append_bytes(&val, sizeof(T)):
!   sizeof(fstring_view) = 16 (data ptr + len) instead of the string
!   content.  gfortran writes a record of LEN(CARD)=80 bytes
!   (4B marker + 80 chars + 4B marker, 88 bytes total); the generated
!   C++ writes 24 bytes (4B marker + 16B view object + 4B marker).
!   The subsequent Fortran READ of LINK1K then hits
!   "*ERROR 906: ERR WITH IOSTAT = 5016 ... RECORD NUMBER 2 ...
!    FOR DATA NAMED "ELEM TEMPERATURE DATA"" — every thermal deck FAILs.
!
! This test reproduces the exact semantic chain: an assumed-length
! CHARACTER dummy is written to an unformatted file and read back.
! Fortran roundtrips the full 80 chars; the generated C++ writes the
! 16-byte fstring_view object, so the read-back mismatches (or errors).
!
! Fortran:  OK (compiles and runs; write/read roundtrip is consistent)
! deepf2c:  FAIL (DIFF — unformatted write of a CHARACTER*(*) arg
!            writes the fstring_view object, not the string content)
program gap_unf_write_charstar_arg
  implicit none
  character(len=80) :: card
  card = 'TEMP     1       1     2.0000'
  call roundtrip(card)
end program

subroutine roundtrip(card)
  implicit none
  character(len=*), intent(in) :: card
  character(len=80) :: readback
  integer :: ios, i
  ios = 0
  open(10, file='unf_char.dat', form='unformatted', status='replace', iostat=ios)
  write(10, iostat=ios) card
  close(10)
  if (ios /= 0) then
    print *, 'GAP FAIL (write iostat =', ios, ')'
    stop
  end if
  open(10, file='unf_char.dat', form='unformatted', status='old', iostat=ios)
  read(10, iostat=ios) readback
  close(10, status='delete')
  if (ios /= 0) then
    print *, 'GAP FAIL (read iostat =', ios, ')'
    stop
  end if
  do i = 1, 80
    if (readback(i:i) /= card(i:i)) then
      print *, 'GAP FAIL (roundtrip mismatch at char', i, ')'
      print *, 'card =[', card, ']'
      print *, 'back =[', readback, ']'
      stop
    end if
  end do
  print *, 'GAP PASS (assumed-length char unformatted roundtrip ok)'
end subroutine
