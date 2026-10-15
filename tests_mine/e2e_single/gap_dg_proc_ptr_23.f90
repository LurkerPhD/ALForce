! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / proc_ptr_23.f90
! Red: CPP_BUILD_FAIL -- cluster name-declaration-mismatch
! Root cause (triage): a name's declaration and its use disagree after
! mangling: ‘pp’ was not declared in this scope; did you mean ‘pp_’?
! ------------------------------------------------------------------------

! { dg-do run }
!
! PR 41106: [F03] Procedure Pointers with CHARACTER results
!
! Contributed by Janus Weil <janus@gcc.gnu.org>

character(len=5) :: str
procedure(character(len=5)), pointer :: pp
pp => abc
print *,pp()
str = pp()
if (str/='abcde') STOP 1
contains
 function abc()
  character(len=5) :: abc
  abc = 'abcde'
 end function abc
end

