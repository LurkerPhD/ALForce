! ------------------------------------------------------------------------
! Provenance: dftbplus src/dftbp/type/oldskdata.F90 (TOldSKData_readFromFile)
!   Triggered by SiC64-xlbomdfast_kpts / SiC64-xlbomdfast-T0_kpts reading
!   pbc-0-3/{Si-C,C-Si,C-C}.skf, whose polynomial header lines contain
!   unit repeat counts like `1*0.0`.
! Root cause: src/alforce/runtime/io.h next_list_value() only strips the
!   `r*` prefix when `count > 1`, so `1*0.0` stays verbatim as "1*0.0"
!   and fails parse_fortran_number() with IOSTAT=5010.
! ------------------------------------------------------------------------
program gap_list_read_repeat_one
  implicit none
  double precision :: a, b, c, d
  integer :: u, ios

  a = -99.0d0
  b = -99.0d0
  c = -99.0d0
  d = -99.0d0
  ios = -1

  open(newunit=u, status='scratch', form='formatted', action='readwrite')
  write(u, '(A)') '1.5 1*0.0 1*2.5 3.5'
  rewind(u)

  read(u, *, iostat=ios) a, b, c, d
  close(u)

  if (ios == 0 .and. a == 1.5d0 .and. b == 0.0d0 &
      .and. c == 2.5d0 .and. d == 3.5d0) then
    print '(A)', 'PASS'
  else
    print '(A,I0,4(A,F6.2))', 'FAIL ios=', ios, &
        ' a=', a, ' b=', b, ' c=', c, ' d=', d
  end if
end program gap_list_read_repeat_one
