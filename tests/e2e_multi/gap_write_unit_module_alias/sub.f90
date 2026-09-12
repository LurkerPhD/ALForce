! gap_write_unit_module_alias — a USE-renamed module variable used both as a
! WRITE unit number (the "text carrier" path: the unit slot reaches lowering
! as a name string) and as an ordinary scalar expression.
!
! `ONLY: unit_out => iount_out` binds the local name `unit_out` to the
! external module's `iount_out`.  Fortran emits the linker symbol only for the
! ORIGINAL name; the alias exists purely in this unit's scope.  So both use
! sites must lower to F2C_ABI_MODULE(gap_write_unit_alias_mod, iount_out) —
! emitting the bare alias `unit_out` leaves an undeclared identifier in the
! generated C++, and emitting the alias as a mangled symbol fails to link.
!
! Sibling of gap_write_unit_module_var, which covers the un-aliased import.
subroutine gap_write_alias_msg()
  use gap_write_unit_alias_mod, only: unit_out => iount_out
  implicit none
  write(unit_out, *) 'hello via alias'
  ! The same alias on the expression path — must resolve to the same symbol.
  if (unit_out /= 6) print *, 'UNEXPECTED UNIT'
end subroutine gap_write_alias_msg
