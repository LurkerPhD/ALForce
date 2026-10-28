! ------------------------------------------------------------------------
! gap_end_prefix_is_not_an_end_stmt
!
! A statement whose FIRST LETTERS are `END` is not an END statement.
! `ENDFIL` and `ENDREC` are ordinary INTEGER variables in NASTRAN-95's
! mis/outmsc.f, assigned at lines 41-42:
!
!       ENDFIL = 0
!       ENDREC = 0
!
! The parser treated `ENDFIL = 0` as the subroutine's END, so the whole rest
! of OUTMSC (243 lines, through `RETURN 1` / `END`) fell OUTSIDE its
! SUBROUTINE and was wrapped in a series of synthetic `implied_program`
! units.  Two consequences, both measured on 012-NASTRAN-95:
!
!   * `mis/outmsc.f` and `mis/outpt2.f` produce no .cpp at all --
!     `IR validation V005: Duplicate function name: MAIN__`, because every
!     `implied_program` emits its own MAIN__ and one file carries six of
!     them; `mis/outpt2.f` additionally reports `V001: goto label_90 has no
!     matching label`, since the labels it jumps to stayed inside OUTMSC's
!     now-truncated body;
!   * a batch conversion and a single-file conversion disagree: alone, the
!     file fails with `H007: unit 'implied_program' references variable
!     'nout'`, because the split-off units lose the COMMON declarations
!     that live above the truncation point.
!
! F2018 6.3.3 lets a name begin with END (`endfil`, `endrec`, `endfile_`,
! `endpoint`), so the discriminator cannot be a prefix match.  The END
! statement family is `END`, `END PROGRAM`, `END SUBROUTINE`, `END
! FUNCTION`, `END MODULE`, `END SUBMODULE`, `END BLOCK DATA`, `END BLOCK`,
! `END INTERFACE`, `END TYPE`, `END ENUM`, `END ASSOCIATE`, `END DO`, `END
! IF`, `END SELECT`, `END WHERE`, `END FORALL`, `END CRITICAL`, `END TEAM`
! and `END FILE` -- each an END keyword followed by a construct keyword or
! the end of the statement.  `ENDFIL` is none of them.
!
! A correct translation keeps all six statements inside S and prints 01.
! ------------------------------------------------------------------------

! { dg-do run }
program end_prefix
  call s()
contains
  subroutine s()
    integer endfil, endrec
    endfil = 0
    endrec = 1
    print '(I1,I1)', endfil, endrec
  end subroutine
end program
