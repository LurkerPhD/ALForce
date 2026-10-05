! gap_char_len_inquiry — CHARACTER(LEN(<external char var>)) length mapped to 1.
!
! Source: benchmarks/MYSTRAN/Source/Modules/CC_OUTPUT_DESCRIBERS.f90
!   CHARACTER(LEN(CC_CMD_DESCRIBERS)) :: STRE_OPT = 'VONMISES'
! where CC_CMD_DESCRIBERS is CHARACTER(8*BYTE) from USE SCONTR.
!
! Prod cycle: SHELL_STRESS_OUTPUTS  Failure: DIFF (Benchmark/SB-ALL-ELEM-TEST.DAT,
!             21 diffs — STRESS output 8th column is SXYMAX instead of VONMISES)
!
! Fortran:   PASS (STRE_OPT == 'VONMISES' is .TRUE. → prints 'Y')
! alforce:   FAIL (DIFF — generated C++ prints 'N')
!
! Root cause: for native (unconverted) modules, ModuleUsePass._scan_module_file
! maps the declared type with the parser's raw length (0 for a LEN(sym)
! inquiry) — CharLenResolutionPass only rewrites HIR declarations of converted
! units.  CHARACTER(LEN(CC_CMD)) with CC_CMD = CHARACTER(8) therefore becomes
! f2c::fstring<1> in the generated header, and
! `F2C_ABI_MODULE(mod_b, stre_opt) == "VONMISES"` is always false → the
! VONMISES/ELSE branch in SHELL_STRESS_OUTPUTS.f90 picks SXYMAX.
module mod_a
  implicit none
  character(8) :: cc_cmd = '        '
end module mod_a
