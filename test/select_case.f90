! SELECT CASE construct
program test_select_case
  implicit none
  integer :: score
  character :: grade

  ! Simple SELECT CASE
  score = 85
  select case (score)
  case (90:100)
    grade = 'A'
  case (80:89)
    grade = 'B'
  case (70:79)
    grade = 'C'
  case (60:69)
    grade = 'D'
  case (:59)
    grade = 'F'
  case default
    grade = '?'
  end select
  write(6, '(a, i3, a, a1)') 'Score:', score, ' Grade:', grade

  ! Multiple values in one CASE
  integer :: day
  day = 3
  select case (day)
  case (1)
    write(6, '(a)') 'Monday'
  case (2, 3, 4, 5)
    write(6, '(a)') 'Weekday'
  case (6, 7)
    write(6, '(a)') 'Weekend'
  case default
    write(6, '(a)') 'Invalid'
  end select

  ! CASE DEFAULT
  integer :: n
  n = 99
  select case (n)
  case (1:10)
    write(6, '(a)') '1-10'
  case (11:20)
    write(6, '(a)') '11-20'
  case default
    write(6, '(a)') 'out of range'
  end select

  ! SELECT CASE with character expression
  character :: ch
  ch = 'z'
  select case (ch)
  case ('a':'m')
    write(6, '(a)') 'first half'
  case ('n':'z')
    write(6, '(a)') 'second half'
  case default
    write(6, '(a)') 'not a letter'
  end select
end program test_select_case
