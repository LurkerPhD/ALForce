C CODEGEN_CHECK
C CHECK: HAS auto &elgp = F2C_ABI_MODULE(model_stuf, elgp);
C CHECK: HAS auto &lunout = F2C_ABI_MODULE(model_stuf, lunout);
C CHECK: HAS f2c::array<f2c_r8, 2> bi(
C CHECK: HAS f2c::write(lunout, "(F8.1)")
C CHECK: NOT 6 * F2C_ABI_MODULE
C CHECK: NOT f2c::write(F2C_ABI_MODULE
C
C     A USE-imported variable is bound ONCE, as a local alias, and the body
C     then names the alias:
C
C         auto &elgp = F2C_ABI_MODULE(model_stuf, elgp);
C
C     Re-spelling the mangled symbol later in the same unit is not a value
C     bug -- it resolves to the same object -- but it gives "what is this
C     name called in this unit?" two answers, and it makes the generated
C     code stop reading like the Fortran it came from.
C
C     The binding used to be missed at exactly two kinds of site, and both
C     were invisible to the pass that does the binding: those sites are not
C     reference NODES but already-RENDERED STRINGS, and a walk over the
C     reference nodes never visits a ``str`` field.
C
C       * a declaration's extent --
C         ``f2c::array<f2c_r8, 2> bi(6, 6 * F2C_ABI_MODULE(model_stuf, elgp))``
C         (14691 sites across the 677 files of one corpus);
C       * an I/O unit --
C         ``f2c::write(F2C_ABI_MODULE(iount1, err), ...)`` (13160 sites).
C
C     So the assertion is stated as a RESULT, not as a mechanism: in this
C     unit the mangled spelling may appear only where it is bound, and the
C     two sites above must name the alias instead.  That survives any
C     rewrite of how the binding is propagated, which a test written
C     against the propagation mechanism would not.
C
C     Anchoring matters here: the identical shape ``6 * elgp`` also occurs
C     in the WRITE statement's element reference (``bi(6, 6 * elgp)``),
C     where it was always correct.  A positive assertion on that shape
C     alone would stay green while the declaration was still mangled --
C     a check that cannot fail.  So the declaration is pinned by its own
C     prefix and the mangled spelling is pinned by a ``NOT``: together they
C     say "the declaration is there AND its extent is not re-mangled",
C     which neither half says alone.
C
C     What is deliberately NOT pinned is the declaration's argument list.
C     It is target-specific, and legitimately so: the gfortran reference
C     build compiles with ``-finit-local-zero`` (see FORT_BASE in
C     tests/cmake/deepf2c_test.cmake) while the ifort one does not, so the
C     converter is told the same thing per target and the gfortran side
C     emits a zero-filling construction (``bi({6, 6 * elgp}, f2c_r8{})``)
C     where the ifort side emits the plain one (``bi(6, 6 * elgp)``).
C     Both put the extent through the alias, which is the question here;
C     pinning either spelling would fail in the other build, which is the
C     same mistake as asserting one integer width in a two-width suite.
      MODULE MODEL_STUF
      INTEGER :: ELGP
      INTEGER :: LUNOUT
      END MODULE MODEL_STUF

      SUBROUTINE BI_BUILD
      USE MODEL_STUF, ONLY: ELGP, LUNOUT
      REAL(8) :: BI(6, 6*ELGP)
      INTEGER I, J
      DO I = 1, 6
        DO J = 1, 6*ELGP
          BI(I, J) = DBLE(I + J)
        END DO
      END DO
      WRITE(LUNOUT,'(F8.1)') BI(1, 1) + BI(6, 6*ELGP)
      END

      PROGRAM P
      CALL BI_BUILD
      END
