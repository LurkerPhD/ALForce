! F and T edit descriptors: an explicit `.0` is a scale-free Fw.0 field, an
! explicit width of 0 is the F0.d unlimited field, a kP scale factor applies
! to F and SURVIVES any other descriptor between them (F2018 13.8.2.6), and a
! backward Tn/TL must not NUL the characters it rewinds over.
!
! Each line of this file was measured against gfortran 15.2; the values are
! what the reference prints.
program fmt_f_zero_scale_and_tab
  character(len=30) :: s
  character(len=40) :: t
  integer :: nbad

  nbad = 0

  ! Fw.0 keeps the point: `3742.`, not printf's `3742`.
  s = ' '
  write(s,'(f10.0)') 3742.
  if (s /= '     3742.') nbad = nbad + 1

  ! A 4P scale factor reaches the F field (F2018 13.8.2.6 applies kP to F).
  s = ' '
  write(s,'(4pf10.0)') 0.3742
  if (s /= '     3742.') nbad = nbad + 1

  ! ... and is NOT cleared by an I or X descriptor in between.
  t = ' '
  write(t,'(4p,i5,f10.0)') 3, 0.3742
  if (t(:15) /= '    3     3742.') nbad = nbad + 1

  ! F0.d is the unlimited field: the value's own width, no padding, no
  ! asterisks; a leading 0 in front of the point is dropped when a fraction
  ! follows it, and kept when d == 0 leaves nothing after the point.
  s = ' '
  write(s,'(f0.0)') 0.0
  if (s(:2) /= '0.') nbad = nbad + 1
  s = ' '
  write(s,'(f0.1)') 0.0
  if (s(:2) /= '.0') nbad = nbad + 1
  s = ' '
  write(s,'(f0.2)') 0.0
  if (s(:3) /= '.00') nbad = nbad + 1
  s = ' '
  write(s,'(f0.3)') 0.0
  if (s(:4) /= '.000') nbad = nbad + 1
  s = ' '
  write(s,'(f0.1)') 0.1
  if (s(:2) /= '.1') nbad = nbad + 1
  ! The sign of a NEGATIVE ZERO under an unlimited F0 field is NOT checked:
  ! gfortran 15.2 prints `-0.` and ifort 2021.4 prints `0.`, so the value is
  ! a property of the compiler's float formatting, not of the Fortran
  ! semantics this case is about (see the narrow-field check below, where
  ! both agree).
  ! A narrow FIELD still asterisk-fills; only w == 0 is unlimited.
  s = ' '
  write(s,'(f1.0)') -0.0
  if (s(:1) /= '*') nbad = nbad + 1

  ! A backward T1 rewrites the record from column 1; the characters written
  ! after it must survive (a NUL at the rewound position truncated the
  ! record to "B").
  s = ' '
  write(s,'(1X,A,T1,A)') 'A', 'B'
  if (s(:2) /= 'BA') nbad = nbad + 1

  print '(A,I3)', 'bad=', nbad
  if (nbad /= 0) stop 1
end program fmt_f_zero_scale_and_tab
