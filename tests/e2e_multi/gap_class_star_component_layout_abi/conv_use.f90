! gap_class_star_component_layout_abi — the CONVERTED consumer.
!
! Declares the type locally (as test_hessian.f90 declares `type(cache_container)
! :: cache`), then hands it to a NATIVE subroutine.  The C++ local is
! default-initialized with f2c::poly::owns = true at byte 24, which the native
! callee reads as the qvec descriptor's data pointer -> free(1) abort.
!
! alforce:   FAIL (CRASHED: free(): invalid pointer inside reset_cache)
! Fortran:   PASS (prints total= 6.0000E+00 PASS)
subroutine conv_use(total)
    use mod_cache_abi, only: cache_container, reset_cache
    implicit none
    real(8), intent(out) :: total
    type(cache_container) :: cache

    call reset_cache(cache)
    total = sum(cache%qvec)
end subroutine conv_use
