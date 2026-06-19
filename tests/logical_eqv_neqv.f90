! LOGICAL operators: .EQV. and .NEQV. (logical equivalence)
program test_logical_eqv_neqv
  implicit none
  logical :: a, b

  a = .true.
  b = .true.
  write(6, '(a, l1)') 'T EQV T:', a .eqv. b
  write(6, '(a, l1)') 'T NEQV T:', a .neqv. b

  b = .false.
  write(6, '(a, l1)') 'T EQV F:', a .eqv. b
  write(6, '(a, l1)') 'T NEQV F:', a .neqv. b

  a = .false.
  b = .false.
  write(6, '(a, l1)') 'F EQV F:', a .eqv. b
  write(6, '(a, l1)') 'F NEQV F:', a .neqv. b

  ! Combined logical expressions
  a = .true.
  b = .false.
  write(6, '(l1)') (a .and. b) .eqv. .false.
  write(6, '(l1)') (.not. a) .eqv. b
  write(6, '(l1)') (a .or. b) .neqv. (a .and. b)
end program test_logical_eqv_neqv
