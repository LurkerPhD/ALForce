!     gap_char2d_substr_assign_variant — discriminating variant of
!     gap_char2d_substr_assign.
!
!     The root-cause fix must read the array's cpp_type shape from the
!     symbol authority and flatten multi-dim element-substring indices into
!     column-major flat subscripts on BOTH the write and read paths.  This
!     variant is engineered so a proxy fix that:
!       (a) only fixes the WRITE path (leaving reads as arr[(i)-1][(j)-1],
!           which does not compile on a flat extern C array), or
!       (b) hardcodes lower bounds to 1 (the module array here is
!           0-based: CHARACTER(16) :: OU4_PART_MAT_NAMES(0:32, 0:4)),
!     fails.  The correct flattening uses the declared lower bounds and
!     the column-major stride ((j - lb2) * 33 + (i - lb1)).
!
!     Fortran:   PASS (compiles and runs, prints PASS)
!     deepf2c:   PASS with the authority fix (flat column-major subscripts
!                on both read and write).
!
      MODULE GAP_CHAR2D_VARIANT_MOD
        IMPLICIT NONE
        CHARACTER(16) :: OU4_PART_MAT_NAMES(0:32, 0:4)
      END MODULE GAP_CHAR2D_VARIANT_MOD
