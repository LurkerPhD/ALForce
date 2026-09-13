! gap_module_proc_rename_owner — module B exports a procedure of the SAME name.
! The two must resolve to distinct linker symbols (__a_m_MOD_shared /
! __b_m_MOD_shared), which is what gfortran emits for the caller below.
module b_m
  implicit none
contains
  integer function shared(x)
    integer, intent(in) :: x
    shared = x + 200
  end function shared
end module b_m
