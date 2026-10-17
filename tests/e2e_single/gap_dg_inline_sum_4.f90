! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / inline_sum_4.f90
! Red: CPP_BUILD_FAIL -- cluster array-constructor-or-operator
! Root cause (triage): array constructor / whole-array operator: no match
! for ‘operator>’ (operand types are ‘f2c::arrs_section<double, 4>’ and
! ‘double’)
! ------------------------------------------------------------------------

! { dg-do compile }
!
! PR fortran/53732
! this was leading to an internal "mismatching comparison operand types"
! error.
!
! Original testcase by minzastro <minzastro@googlemail.com>
! Fixed by Dominique Dhumieres <dominiq@lps.ens.fr>

program test
implicit none

real(8) arr(4,4,4,4)

arr(:,:,:,:) = 1d0

arr(1,:,:,:) = sum(arr, dim=1, mask=(arr(:,:,:,:) > 0d0))

end program test
