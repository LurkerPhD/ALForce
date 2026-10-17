! alforce gap: the G edit descriptor's UNLIMITED forms — G0.d and bare G0
!
! Source: gcc-15 gfortran.dg/fmt_g.f (PR47285 "G format outputs wrong number
!   of characters"), pr114618.f90 and pr96436_3.f90; mined as
!   tests_mine/e2e_single/gap_dg_fmt_g.f, gap_dg_pr114618.f90,
!   gap_dg_pr96436_3.f90 (all DIFF: the generated record was a padded
!   fixed-width field where the reference has the value's own text).
!
! G0.d is the UNLIMITED form of the G edit descriptor: w is omitted, so the
! processor selects the field width and the field is exactly the value's own
! text — no padding, no asterisk fill, no four trailing blank columns
! (G0.2 of 12.36 is "12.", not a 12-column field).  Bare G0 omits d as well.
! G w . d E e is the fixed-width form, whose exponent carries exactly e
! digits and whose value columns are w-(e+2).
!
! Every case below is one on which gfortran 15.2 and ifort 2021.4 AGREE (the
! two processors differ on the leading zero of a G0.d F field, on bare G0's
! default d, and on whether the E arm is taken after a rounding carry), so
! this case is compiler-independent.  All output fields are kind-independent
! too, so the i4 and i8 configurations see the same strings.
program g_format_unlimited
  implicit none
  character(len=32) :: b, want
  integer :: nfail

  nfail = 0

  ! A G item that is not REAL is edited as A, I or L (F2018 13.10.5.3), and
  ! G0's field is the value's own width for those too.
  write (b, '(G0,"|")') 42
  want = '42|'
  call check('G0 integer', b, want)
  write (b, '(G0,"|")') -7
  want = '-7|'
  call check('G0 negative integer', b, want)
  write (b, '(G0,"|")') 'RADIX'
  want = 'RADIX|'
  call check('G0 character', b, want)
  write (b, '(G0,"|")') .true.
  want = 'T|'
  call check('G0 logical true', b, want)
  write (b, '(G0,"|")') .false.
  want = 'F|'
  call check('G0 logical false', b, want)

  ! G0.d — the F arm: d significant digits, minimal field, no trailing blanks.
  write (b, '(G0.2,"|")') 12.36
  want = '12.|'
  call check('G0.2 on 12.36', b, want)
  write (b, '(G0.2,"|")') -1.5
  want = '-1.5|'
  call check('G0.2 on -1.5', b, want)
  write (b, '(G0.5,"|")') 1234.5
  want = '1234.5|'
  call check('G0.5 on 1234.5', b, want)
  write (b, '(G0.5,"|")') -10000.0
  want = '-10000.|'
  call check('G0.5 on -10000.', b, want)
  write (b, '(G0.5,"|")') 99.9d0
  want = '99.900|'
  call check('G0.5 on 99.9', b, want)
  write (b, '(G0.7,"|")') 1234.5d0
  want = '1234.500|'
  call check('G0.7 on 1234.5', b, want)

  ! G w . d E e — fixed width, exponent spelled with exactly e digits.
  write (b, '(G24.4E3,"|")') 1.0d100
  want = '             0.1000E+101|'
  call check('G24.4E3 on 1e100', b, want)
  write (b, '(G20.5E5,"|")') 0.00012345d0
  want = '      0.12345E-00003|'
  call check('G20.5E5 on 1.2345e-4', b, want)
  write (b, '(G20.4E2,"|")') 1.0d100
  want = '********************|'
  call check('G20.4E2 exponent overflow', b, want)
  write (b, '(G16.5E5,"|")') -10000.0d0
  want = '  -10000.       |'
  call check('G16.5E5 on -10000.', b, want)

  if (nfail /= 0) then
     write (*, '(I0," field(s) wrong")') nfail
     stop 1
  end if
  write (*, '(A)') 'PASS'

contains

  subroutine check(label, got, ideal)
    character(len=*), intent(in) :: label
    character(len=32), intent(in) :: got
    character(len=32), intent(in) :: ideal
    if (got == ideal) then
       write (*, '(A,"  ok    [",A,"]")') label, got
    else
       write (*, '(A,"  FAIL  [",A,"] want [",A,"]")') label, got, ideal
       nfail = nfail + 1
    end if
  end subroutine check

end program g_format_unlimited
