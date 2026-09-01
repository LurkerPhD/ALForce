! gap_derived_type_dummy_arg_use_imported — converted unit: module subroutine
! whose dummy argument is a derived type USE-imported from types_mod,
! mirroring COMPUTE_OUTPUT_TARGETS_MOD's COMPUTE_OUTPUT_TARGETS.
module compute_targets_mod
  use types_mod, only: output_targets
  implicit none
contains
  subroutine compute_output_targets(request_out)
    type(output_targets), intent(out) :: request_out
    logical :: found_print
    logical :: found_plot

    found_print = .true.
    found_plot  = .false.
    request_out%write_f06 = found_print
    request_out%write_op2 = found_plot
    request_out%write_pch = found_print .and. found_plot
  end subroutine compute_output_targets
end module compute_targets_mod
