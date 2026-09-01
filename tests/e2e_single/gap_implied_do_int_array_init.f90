! gap_implied_do_int_array_init — INTEGER array initialized with an
! implied-DO array constructor ( (/(I, I=1,10)/) ) in a MODULE loses its
! initializer during conversion: deepf2c emits the array as a plain
! zero-initialized static (f2c_integer jf[10];) instead of {1,2,...,10}.
! The CHARACTER equivalent (e.g. IERRFL(10) = (/'N',.../)) IS expanded
! correctly, so the bug is specific to INTEGER arrays whose constructor
! elements are not compile-time constants of the same value.
!
! Impact (MYSTRAN Modules/SCONTR.f03): JF(10) = (/(I, I=1,10)/) and
! IBIT(0:15) = (/(2**I, I=0,15)/) came out all-zero.  BD_PARAM passes
! JF(5) (=0 instead of 5) as IFLD into I4FLD, which then writes
! IERRFL(IFLD-1) = IERRFL(-1) → out-of-bounds write → gfortran fortify
! "__memcpy_chk: buffer overflow detected" → SIGABRT (CRASHED
! 103_one_subcase.bdf in the MYSTRAN benchmark).
!
! Fortran:   PASS (prints 1..10 and 1,2,4,...,32768)
! deepf2c:   FAIL (arrays are zero-initialized; prints 0s)
module gap_mod
integer :: i
integer :: jf(10) = (/(i, i=1,10)/)
integer :: ibit(0:15) = (/(2**i, i=0,15)/)
end module gap_mod

program gap_implied_do_int_array_init
use gap_mod
implicit none

write(*, '(10I3)') jf
write(*, '(16I6)') ibit
end
