! gap_guarded_macro_decl_arm_unbound.F90
!
! Origin: benchmark/023-prima/prima/fortran/common/consts.F90 (with ppf.h)
!
!     ppf.h:      #if !defined PRIMA_HP_AVAILABLE
!                 #if (defined __NAG_COMPILER_BUILD && __NAG_COMPILER_BUILD > 7200)
!                 #define PRIMA_HP_AVAILABLE 1
!                 #else
!                 #define PRIMA_HP_AVAILABLE 0
!                 #endif
!                 #endif
!     consts.F90: #if PRIMA_INTEGER_KIND == 0
!                 integer, parameter :: IK = IK_DFT
!                 #elif PRIMA_INTEGER_KIND == 16
!                 integer, parameter :: IK = INT16
!                 ...
!                 #else
!                 integer, parameter :: IK = IK_DFT
!                 #endif
!                 (same shape for RP, SYMTOL_DFT, ...)
!
! The 023-prima conversion at HEAD reports, for consts.F90 alone:
!
!     error[E_UNBOUND]: [proof_unknown] unbound reference 'rp':
!                       guard not covered by visible declaration
!     error[E_UNBOUND]: [proof_unknown] unbound reference 'ik': ...
!     error[E_UNBOUND]: [proof_unknown] unbound reference 'hp': ...
!     error[E_UNBOUND]: [proof_unknown] unbound reference 'qp': ...
!
! consts_mod then produces no .cpp, every consumer module fails with
! [R3] unresolved module 'consts_mod', and all 71 stems — including
! c/bobyqa_c.f90, the stem the loop stopped on — end with "no output from
! pipeline".  The stem's own source is not the cause: converting
! c/bobyqa_c.f90 alone gives the same missing-module cascade, and
! consts.F90 alone reproduces the E_UNBOUND set.
!
! Mechanism (measured, one file each): the declaration of a PARAMETER sits
! inside a `#if MACRO == v / #else` pair whose controlling macro is itself
! defined inside an unfoldable `#if !defined MACRO` / `#if defined
! __NAG_COMPILER_BUILD` choice.  The preprocessor design keeps every branch,
! so the declaration and its use each carry a symbolic guard; no arm's guard
! is provably covered by the declaration's, and collection validation reports
! the reference unbound.
!
! Discriminant (all measured on the current tree, one file each, same
! guarded declaration in every case):
!     #define GAP_F 0                                     -> converts, PASS
!     #ifndef GAP_F / #define GAP_F 0 / #endif            -> converts, PASS
!     #if defined __NAG_COMPILER_BUILD / #define GAP_F 1
!       / #else / #define GAP_F 0 / #endif  (no outer)    -> converts, PASS
!     #if !defined GAP_WRAP  (outer guard names ANOTHER
!       macro) wrapping the two-arm definition above      -> converts, PASS
!     #if !defined GAP_F  (outer guard names THIS macro)
!       wrapping the two-arm definition above             -> E_UNBOUND, FAIL
!   i.e. the axis is the definition guard referring to the macro it defines
!   (`#if !defined M` / ... / `#define M`), combined with a symbolic two-arm
!   replacement.  ppf.h uses exactly that idiom for PRIMA_HP_AVAILABLE /
!   PRIMA_QP_AVAILABLE.
!
! Not a regression of 5b6daf63a: at its parent (504796477) the same file
! still fails, with E_UNBOUND on rp/ik/hp/qp plus E_UNSUP [R2] on DEBUGGING
! and MHM.  At HEAD the E_UNSUP pair is gone but the E_UNBOUND set remains,
! so this case pins a pre-existing defect that the earlier fix narrowed.
!
! Fortran: PASS — no compiler defines __NAG_COMPILER_BUILD, so both take the
!          #else arm; the program prints "ok N=3 K=8" and exits 0 with empty
!          stderr under gfortran/ifort x i4/i8.
! alforce: FAIL — E_UNBOUND unbound reference 'k'; no .cpp produced.

#if !defined GAP_HP_AVAILABLE
#if defined __NAG_COMPILER_BUILD
#define GAP_HP_AVAILABLE 1
#else
#define GAP_HP_AVAILABLE 0
#endif
#endif

module gap_gmda_mod
  implicit none
  integer, parameter :: N = 3
#if GAP_HP_AVAILABLE == 1
  integer, parameter :: K = 16
#else
  integer, parameter :: K = 8
#endif
end module gap_gmda_mod

program gap_guarded_macro_decl_arm_unbound
  use gap_gmda_mod, only : N, K
  implicit none
  if (N /= 3) stop 1
  if (K /= 8) stop 2
  print '(A,I0,A,I0)', 'ok N=', N, ' K=', K
end program gap_guarded_macro_decl_arm_unbound
