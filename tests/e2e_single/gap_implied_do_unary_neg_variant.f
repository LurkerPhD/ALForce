C gap_implied_do_unary_neg_variant.f
C Discriminating variant of gap_implied_do_unary_neg: implied-DO bodies
C with unary minus in shapes beyond the plain -A(J) form.  A proxy fix
C that special-cases only '-<identifier>(' (array element / call) would
C pass the base test but fail on the parenthesized and binary-expression
C shapes below — the body item must be parsed as a full prefix-unary
C expression.
      PROGRAM GAP_IDO_UNARY_NEG_VAR
      REAL A(6)
      DATA A /1.0, 2.0, 3.0, 4.0, 5.0, 6.0/
      WRITE(*,9001) (-A(J+1),J=1,5)
 9001 FORMAT(5(1X,F4.1))
      WRITE(*,9002) (-(A(J)+1.0),J=1,3)
 9002 FORMAT(3(1X,F4.1))
      WRITE(*,9003) (-A(J)*2.0,J=1,3)
 9003 FORMAT(3(1X,F4.1))
      END
