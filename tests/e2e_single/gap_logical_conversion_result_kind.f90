! LOGICAL(L [, KIND]) result kind (F2018 16.9.121): the KIND selector's
! kind when present, else DEFAULT logical — never the kind of L.
! Reduced from prima/c/bobyqa_c.f90, where a logical(c_bool) callback flag is
! converted with logical(flag, kind(terminate)).
program logical_result_kind
  use iso_c_binding, only: c_bool
  implicit none
  logical(c_bool) :: flag
  logical :: terminate
  logical(8) :: wide
  integer :: nbad
  nbad = 0
  flag = .true.
  terminate = logical(flag, kind(terminate))
  wide = logical(terminate, 8)
  if (kind(logical(flag, kind(terminate))) /= kind(terminate)) nbad = nbad + 1
  if (kind(logical(flag)) /= kind(.true.)) nbad = nbad + 1
  if (kind(logical(terminate, 8)) /= 8) nbad = nbad + 1
  if (kind(logical(terminate, c_bool)) /= c_bool) nbad = nbad + 1
  if (.not. terminate) nbad = nbad + 1
  if (.not. wide) nbad = nbad + 1
  if (.not. logical(.not. flag .eqv. .false._c_bool)) nbad = nbad + 1
  if (nbad == 0) then
    print *, 'PASS'
  else
    print *, 'FAIL', nbad
  end if
end program
