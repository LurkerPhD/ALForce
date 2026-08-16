! gap_module_char_substr_index — native Fortran entry point.
! ALLOCATE stays in native Fortran so the converted unit contains only the
! subscript+substring access under test (no ALLOCATE → resize lowering).
program driver
  use gap_etype_mod
  implicit none
  character(1) :: res
  allocate(etype(2))
  etype(1) = 'HEXA8   '
  etype(2) = 'ROD     '
  call gap_s(1, res)
  write(6,'(a)') res
  call gap_s(2, res)
  write(6,'(a)') res
end program driver
