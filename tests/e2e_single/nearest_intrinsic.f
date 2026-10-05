C     NEAREST(X, S) — the processor-dependent number closest to X in the
C     direction of S (F90 intrinsic; gfortran INLINES it, so a correct
C     translation needs no external symbol).
C
C     Every SCALAR use of the intrinsic is exercised: single and double
C     precision, S positive (toward +inf) and negative (toward -inf), X
C     positive, zero and negative, an operand that is an EXPRESSION rather
C     than a bare variable, and two calls on one line.  Full precision is
C     printed because the results are ADJACENT representable numbers — a
C     coarser edit descriptor would print the same text for a right and a
C     wrong answer.
C
C     The ELEMENTAL ARRAY form (`A = NEAREST(ARRAY, S)`) is deliberately
C     NOT here: elemental-array application of an intrinsic is a separate,
C     pre-existing gap that affects SIGN and the rest alike, so exercising
C     it here would file it against this intrinsic.
      program pnearest
      implicit none
      real             :: x, sp_up, sp_dn, sp_zero
      double precision :: dx, dp_up, dp_dn, dp_zero

      x  = 1.0
      dx = 1.0d0

C     --- single precision, both directions ---
      sp_up = nearest(x, 1.0)
      sp_dn = nearest(x, -1.0)
      write(*,'(A,ES15.8)') 'sp up    = ', sp_up
      write(*,'(A,ES15.8)') 'sp dn    = ', sp_dn

C     --- zero steps to the smallest subnormal, in the sign of S ---
      sp_zero = nearest(0.0, 1.0)
      write(*,'(A,ES15.8)') 'sp zero+ = ', sp_zero
      write(*,'(A,ES15.8)') 'sp zero- = ', nearest(0.0, -1.0)

C     --- negative X: toward +inf is toward zero ---
      write(*,'(A,ES15.8)') 'sp neg+  = ', nearest(-1.0, 1.0)
      write(*,'(A,ES15.8)') 'sp neg-  = ', nearest(-1.0, -1.0)

C     --- double precision, both directions ---
      dp_up = nearest(dx, 1.0d0)
      dp_dn = nearest(dx, -1.0d0)
      write(*,'(A,ES24.17)') 'dp up    = ', dp_up
      write(*,'(A,ES24.17)') 'dp dn    = ', dp_dn

C     --- double zero, an EXPRESSION operand, and two calls on one line ---
      dp_zero = nearest(0.0d0, 1.0d0)
      write(*,'(A,ES24.17)') 'dp zero+ = ', dp_zero
      write(*,'(A,ES24.17)') 'dp expr  = ',
     +     nearest(dx*2.0d0, 1.0d0) - dx*2.0d0
      write(*,'(A,ES24.17)') 'dp pair  = ',
     +     nearest(dx, 1.0d0) - nearest(dx, -1.0d0)
      end
