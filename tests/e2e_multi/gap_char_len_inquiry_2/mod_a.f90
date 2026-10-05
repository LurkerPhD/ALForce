! gap_char_len_inquiry_2 — CHARACTER(LEN(<external char var>)) length mapped
! to 1, ALL modules converted to C++ (full-project mode).
!
! Source: benchmarks/MYSTRAN/Source/Modules/SCONTR.f03 +
!         benchmarks/MYSTRAN/Source/Modules/CC_OUTPUT_DESCRIBERS.f90 +
!         benchmarks/MYSTRAN/Source/LK9/L92/SOLID_STRESS_OUTPUTS.f90
!   SCONTR:   CHARACTER(8*BYTE) :: CC_CMD_DESCRIBERS(NCCCD)   ! array
!   CC_OUTPUT_DESCRIBERS: CHARACTER(LEN(CC_CMD_DESCRIBERS)) :: STRE_OPT = 'VONMISES'
!
! Prod cycle: SOLID_STRESS_OUTPUTS  Failure: DIFF
!   (Benchmark/SB-HEXA08-02-02-020-CANT-AR1-RED-2x2x2.DAT, 21 diffs — the
!   von Mises column shows SIG_OCT (== MEAN) instead of VONMISES)
!
! Unlike gap_char_len_inquiry (modules stay native Fortran), here EVERY file
! is converted — the MYSTRAN edd pipeline converts all 1961 sources together,
! so CC_OUTPUT_DESCRIBERS is a *converted* module and SOLID_STRESS_OUTPUTS
! reaches STRE_OPT through the cross-file converted-module USE path.
!
! Root cause: ModuleUsePass (#3) snapshots module-variable types into
! ctx.module_vars BEFORE CharLenResolutionPass (#9) resolves the LEN()
! inquiry; CharLenResolutionPass rewrites the HIR declaration + global symbol
! table, but never refreshes the ctx.module_vars snapshot.  The cross-file
! extern declaration therefore still uses f2c::fstring<1> and
! `stre_opt == "VONMISES"` is always false → the ELSE branch is taken.
!
! Fortran:   PASS (STRE_OPT == 'VONMISES' is .TRUE. → prints 'Y')
! alforce:   FAIL (DIFF — generated C++ prints 'N')
module mod_a
  implicit none
  character(8) :: cc_cmd(4)
end module mod_a
