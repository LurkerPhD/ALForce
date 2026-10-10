! gap_module_param_intrinsic_value_use — a MODULE INTEGER PARAMETER whose
! value is an intrinsic inquiry expression is NOT exported by its module
! header, and a consumer that USE-imports it emits a BARE identifier:
!
!     f2c::write(6, "(A,I0,A,I0)"), "nbase=", nbase, ...
!                                               ^^^^^
!     error: 'nbase' was not declared in this scope
!
! The module header exports the variable (the initializer's value is folded
! into the .cpp as a `constexpr`), but nothing declares the name where the
! consumer can see it — neither an `extern` in the module header nor a
! `constexpr` in the consumer's own translation unit:
!
!     params_mod.h : (only the runtime includes — the PARAMETER is absent)
!     params_mod.cpp: constexpr f2c_i4 nbase = 12;
!     user_sub.cpp : f2c::write(6, ...), "nbase=", nbase, ...
!
! The same name in a non-expression position IS folded, so the failure is
! specific to a reference that reaches the emitter as an expression operand:
! the array bound in `real :: v(nbase)` is folded to 12, while `print *,
! nbase` is not.
!
! Trigger condition: the initializer contains an intrinsic inquiry function
! (`precision`, `range`, `digits`, ...).  A literal- or arithmetic-valued
! module PARAMETER is folded correctly in BOTH positions and is exported by
! the module header, so it does not reproduce.
!
! Source: benchmarks/016-json-fortran/json-fortran — baseline full-C++
! sweep (build_jsonfortran/f2c_log/baseline.log), 5 x
! "'max_numeric_str_len' was not declared in this scope",
! "the value of 'state_initial' is not usable in a constant expression",
! plus real_precision / real_exponent_digits / maxexp in the same file.
! json_parameters.F90 declares
!     integer(IK),parameter :: real_precision = rp_safety_factor*precision(1.0_RK) + rp_addl_safety
!     integer(IK),parameter :: max_numeric_str_len = real_precision + real_exponent_digits + 6_IK
! and json_value_module.F90 does `use json_parameters`, then references them
! from expressions.
!
! Fortran: PASS (prints "PASS: nbase=12 size=12", exit 0)
! alforce: FAIL (BUILD_FAIL: 'nbase' was not declared in this scope)
module params_mod
  implicit none
  integer, parameter :: nbase = precision(1.0) + 6
end module params_mod
