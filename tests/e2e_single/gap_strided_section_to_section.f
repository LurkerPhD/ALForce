C     gap_strided_section_to_section — a STRIDED section on BOTH sides of an
C     array assignment does not compile.
C
C     Fortran:
C
C         A(1:7:2) = A(2:8:2)
C
C     is a well-defined array assignment (three elements each side, same
C     shape).  deepf2c lowers the strided LEFT-hand side as a destination
C     loop over the section's element positions, but then has to write the
C     RIGHT-hand side as a single element of that loop — and the RHS is
C     itself a strided section, so the emitted statement assigns a
C     ``slice_proxy`` to an ``int``:
C
C         for (f2c_i4 _lv_st = 1; _lv_st <= 7; _lv_st += 2) {
C             a(_lv_st) = a({2, 8, 2});      // slice_proxy -> int
C         }
C
C         error: cannot convert 'f2c::arr<int,1>::slice_proxy' to 'int'
C                 in assignment
C
C     So the converted program fails to BUILD.  The corrected form must
C     index the RHS by the loop position (element k of the destination takes
C     element k of the source: 2, 4, 6), i.e. the loop variable cannot be
C     used directly as the source subscript.
C
C     Fortran: 20 20 40 40 60 60 80 80
C
C     A strided-section SOURCE is otherwise supported (the existing
C     gap_module_strided_section_assign covers a scalar RHS and a
C     USE-imported destination); what is missing is a section on BOTH sides.
C     The pattern is absent from the three corpora's generated trees at the
C     time of writing, so this is a latent gap, not an active corpus failure.
      PROGRAM GAP_STRIDED_SEC2SEC
      INTEGER A(8), I
      DO 10 I = 1, 8
        A(I) = I * 10
   10 CONTINUE
      A(1:7:2) = A(2:8:2)
      WRITE (*, 900) (A(I), I = 1, 8)
  900 FORMAT (20I5)
      END
