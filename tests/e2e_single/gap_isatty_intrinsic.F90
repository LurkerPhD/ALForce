program gap_isatty_intrinsic
   use, intrinsic :: iso_fortran_env, only : output_unit
#if defined __INTEL_COMPILER
   use ifport, only : isatty
#endif
   implicit none
   logical :: res

   res = .false.
   res = isatty(output_unit)
   print '(a,l1)', 'isatty=', res
end program gap_isatty_intrinsic
