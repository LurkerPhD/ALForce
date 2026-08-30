C gap_implied_do_unary_neg.f
C Source: MYSTRAN/Source/LK9/L92/GP_FORCE_BALANCE_PROC.f90 (line ~497)
C         WRITE(F06,9207) (-FG1(J),J=1,6)   ! inertia force
C Pattern: WRITE with an implied DO whose body is a unary-negated expression.
C          The parser's _parse_implied_do_body_item accepts '-' only before a
C          numeric literal; '-A(J)' falls through, implied-DO detection fails,
C          and the io_list is flattened to the three items (-A(J), J=1, 6),
C          lowering to:
C              f2c::write(6, fmt), -(a(j)), 1, 6;
C          (emits ONE value with a stale/out-of-range loop variable) instead of:
C              f2c::write(6, fmt), f2c::ido(1, 6, [=](f2c_i4 j){ return -(a(j)); });
C gfortran: OK   (6 values printed)
C deepf2c:  DIFF (only the first value is emitted)
      PROGRAM GAP_IDO_UNARY_NEG
      REAL A(6)
      DATA A /1.0, 2.0, 3.0, 4.0, 5.0, 6.0/
      WRITE(*,9001) (-A(J),J=1,6)
 9001 FORMAT(6(1ES14.6))
      END
