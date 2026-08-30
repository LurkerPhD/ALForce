      PROGRAM MAIN

! Fortran consumer of GAP_MOD, analogous to MYSTRAN Interfaces files that
! `USE DOF_TABLES, ONLY: ...`.  In the reference (all-Fortran) build this
! resolves GAP_MOD's real .mod and runs.  In the mixed build the module is
! converted to C++, so main.f90 resolves the STUB .mod — which failed to
! compile (see gap_mod_def.f90) — and the build fails with
! `Cannot open module file 'gap_mod.mod'`.

      USE GAP_MOD, ONLY: TSET
      IMPLICIT NONE
      ALLOCATE(TSET(2,2))
      TSET = 'OK'
      WRITE(*, '(A)') 'gap_module_stub_char_len_inquiry_ok'
      WRITE(*, '(A)') TSET(1,1)
      DEALLOCATE(TSET)
      END PROGRAM MAIN
