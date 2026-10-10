!     A generic interface may name SEVERAL specifics on one MODULE PROCEDURE
!     line (F2018 C.10.3):
!
!         interface add
!            module procedure add_i, add_r
!         end interface add
!
!     Round-26 audit, O1.  `parse_interface` read the FIRST identifier after
!     `MODULE PROCEDURE` and then `skip_to_eol()`, so every later name was
!     dropped from `iface.procedures` -- the candidate set generic resolution
!     matches against.  A call that matched a LATER specific was never
!     rewritten and the generic name reached the emitter verbatim:
!
!         f2c::write(6, "(A,F4.1)"), "real: ", add(1.5f, 2.5f);
!         error: 'add' was not declared in this scope
!
!     The single-name form hides it: `add_i` happens to be the captured first
!     name, so the integer call resolved and only the real one broke.  Both
!     calls are therefore printed, and the int/real pair is what makes the
!     LATER specific the variable under test.
!
!     Zero corpus coverage (neither MYSTRAN nor NASTRAN-95 writes a
!     comma-form MODULE PROCEDURE), so the reference is gfortran's own
!     output rather than a written-down expectation.
!
!     This was kept in tests/unit/ on the claim that the reference gfortran
!     REJECTS the fixture under the i8 flags (`-fdefault-integer-8
!     -fdefault-real-8 -fdefault-double-8`) -- measured stale: `gfortran
!     -fsyntax-only` accepts it under every flag combination, all three
!     together included.  It is a plain run-and-diff case, so it lives here.
      MODULE MGEN
      INTERFACE ADD
         MODULE PROCEDURE ADD_I, ADD_R
      END INTERFACE ADD
      CONTAINS
      INTEGER FUNCTION ADD_I(A, B)
      INTEGER A, B
      ADD_I = A + B
      END FUNCTION ADD_I
      REAL FUNCTION ADD_R(A, B)
      REAL A, B
      ADD_R = A + B
      END FUNCTION ADD_R
      END MODULE MGEN

      PROGRAM GAPGENLIST
      USE MGEN
      PRINT '(A,I0)', 'int: ', ADD(1, 2)
      PRINT '(A,F4.1)', 'real: ', ADD(1.5, 2.5)
      END
