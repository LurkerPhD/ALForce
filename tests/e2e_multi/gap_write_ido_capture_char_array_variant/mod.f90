! gap_write_ido_capture_char_array_variant — discriminant variant of
! gap_write_ido_capture_char_array: the SAME cross-file module
! explicit-shape array WRITE implied-DO capture bug, but with a
! REAL (numeric) module array instead of CHARACTER.
!
! A CHARACTER-only proxy fix (keying the reference capture on the
! f2c::fstring element type) passes the original gap but fails here:
! the REAL module array also lowers to a bare C array
!   extern f2c_real F2C_ABI_MODULE(mod, rv)[]
! aliased by a local reference (bind_module_aliases), and C++ forbids
! capturing an array by value regardless of element type.  The generic
! fix — capture every bare-C-array module variable referenced in the
! implied-DO body by reference (``[=, &rv]``) — passes both.
!
! Fortran:   PASS (compiles and runs, prints the real sequence + PASS)
! deepf2c:   FAIL without the fix (CPP_BUILD_FAIL — capture by copy of
!            incomplete type 'float []'), PASS with it.
      MODULE GAP_VMOD
        IMPLICIT NONE
        REAL :: RV(0:49)
      END MODULE GAP_VMOD
