! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr91566.f90
! Red: CPP_BUILD_FAIL -- cluster array-constructor-or-operator
! Root cause (triage): array constructor / whole-array operator: no
! matching function for call to ‘merge(<brace-enclosed initializer list>,
! int, <brace-enclosed initializer list>)’
! ------------------------------------------------------------------------

! { dg-do compile }
! Code contributed by Gerhard Steinmetz
program p
   call q
   call r
end program p

subroutine q
   print *, -merge([3,4], 0, [.false.,.true.])
end

subroutine r
   print *, 2 + merge([3,4], 0, [.false.,.true.])
end
