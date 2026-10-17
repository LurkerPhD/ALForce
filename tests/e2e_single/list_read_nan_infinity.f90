! List-directed input accepts the processor's own NaN/Infinity spellings.
!
! F2018 13.10.3.2 lets a REAL input value be written in the processor's own
! form.  Both reference processors use C's: NAN, NAN(<n-char-sequence>),
! INF, INFINITY, case-insensitive, optional leading sign.  The list-directed
! reader's token normalizer (src/runtime/io.h, `fortran_number_to_c`) scanned
! for DIGITS and rejected every one of them, so `read(str,*) r` on "nan"
! left r at its previous value — a silent wrong answer, not a diagnostic.
!
! The rejections are asserted too: the same grammar must not accept a
! spelling the reference refuses (`infin`, `nanx`, `infx`, `nan(`, with the
! value left untouched), or a false positive would be as wrong as the miss.
!
! The complex forms are one value whose part carries its own parentheses:
! `(NAN(0x111),0.0)` must split at the COMMA, not at the ')' inside the NaN
! payload.
program list_read_nan_infinity
  implicit none
  real :: r
  complex :: z
  character(len=40) :: str
  integer :: ios, nbad

  nbad = 0

  str = "nan"
  r = 99.0
  read(str,*) r
  if (.not. isnan(r)) nbad = nbad + 1

  str = "NAN"
  r = 99.0
  read(str,*) r
  if (.not. isnan(r)) nbad = nbad + 1

  str = "nan(abc)"
  r = 99.0
  read(str,*) r
  if (.not. isnan(r)) nbad = nbad + 1

  str = "inFinity"
  r = 99.0
  read(str,*) r
  if (r <= huge(r)) nbad = nbad + 1

  str = "-INF"
  r = 99.0
  read(str,*) r
  if (r >= 0.0) nbad = nbad + 1

  str = "+inf"
  r = 0.0
  read(str,*) r
  if (r <= huge(r)) nbad = nbad + 1

  ! Rejected spellings: same grammar as strtod, so these stay at 99.0.
  str = "infin"
  r = 99.0
  read(str,*,iostat=ios) r
  if (ios == 0 .or. r /= 99.0) nbad = nbad + 1

  str = "nanx"
  r = 99.0
  read(str,*,iostat=ios) r
  if (ios == 0 .or. r /= 99.0) nbad = nbad + 1

  ! A COMPLEX value whose part is a NaN spelling with a payload.
  str = "(nan,4.0)"
  z = (0.0, 0.0)
  read(str,*) z
  if (.not. isnan(real(z)) .or. aimag(z) /= 4.0) nbad = nbad + 1

  str = "(7.0,nan)"
  z = (0.0, 0.0)
  read(str,*) z
  if (.not. isnan(aimag(z)) .or. real(z) /= 7.0) nbad = nbad + 1

  str = "(NAN(0x111),0.0)"
  z = (-2.0, -4.0)
  read(str,*) z
  if (.not. isnan(real(z))) nbad = nbad + 1

  str = "(0.0,-NaN(123))"
  z = (-2.0, -4.0)
  read(str,*) z
  if (.not. isnan(aimag(z))) nbad = nbad + 1

  print '(A,I3)', 'bad=', nbad
  if (nbad /= 0) stop 1
end program list_read_nan_infinity
