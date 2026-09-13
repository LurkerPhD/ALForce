! gap_module_proc_rename_owner — module B exports a procedure of the SAME name.
! The two must resolve to distinct linker symbols (__a_m_MOD_compute /
! __b_m_MOD_compute), which is what gfortran emits for the caller.
module b_m
  implicit none
contains
  integer function compute(x)
    integer, intent(in) :: x
    compute = x + 200
  end function compute
end module b_m
