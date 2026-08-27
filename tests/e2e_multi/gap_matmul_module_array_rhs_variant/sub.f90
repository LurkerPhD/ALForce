! gap_matmul_module_array_rhs_variant — external (unconverted) module
! arrays as DOT_PRODUCT operands and as the target of a whole-array
! assignment whose RHS is TRANSPOSE (a non-matmul array-valued intrinsic).
! A matmul-only fix (operand wrap or whole-assign special case) leaves both
! patterns a BUILD_FAIL, so this variant discriminates the generic fix.
subroutine work_v ( t1, s )
  use gap_mm_rhs_mod_v, only : alpvec, w
  implicit none
  double precision :: t1(4,6)
  double precision :: s
  alpvec = transpose(t1)
  s = dot_product(w, w)
end subroutine work_v
