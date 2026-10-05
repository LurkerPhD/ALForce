! gap_module_use_derived_type — converted unit that imports a derived-type
! module variable from an external (unconverted) module.  alforce emits
! `extern output_targets F2C_ABI_MODULE(output_targets_mod, spcf_out);` in
! sub.h, but the `struct output_targets` definition lives only in mod.h (the
! defining module's header) which sub.h never includes → BUILD_FAIL.
!
! Fortran:   PASS (sets spcf_out%write_f06 = .false.)
! alforce:   FAIL (build: 'output_targets' does not name a type)
subroutine cc_spcf
  use output_targets_mod, only: spcf_out
  implicit none
  spcf_out%write_f06 = .false.
end subroutine cc_spcf
