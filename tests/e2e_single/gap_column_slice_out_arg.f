C gap_column_slice_out_arg.f
C Source: benchmarks/MYSTRAN/Source/EMG/EMG4/MITC_CONTRAVARIANT_BASIS.f90
C Production cycle: EMG4/MITC_CONTRAVARIANT_BASIS   Failure: DIFF
C   (raasch_hook_k6rot_10.0.bdf: 21 diffs — stiffness matrix singular,
C    AUTOSPC jumps 12->3994 DOF, SUPERLU factorization error 3944)
C Fortran:   passes (compiles and runs, exit 0)
C deepf2c:   fails (generated C++ output is all zeros — slice write lost)
C
C Root cause: a 2D array column section passed as an INTENT(OUT)/write
C argument to a CALL is lowered to f2c_arg(arr.slice({r0},{r1})).  The
C 2D slice() (src/runtime/array_v2.h) returns a TEMPORARY copy
C (arr<T,1>), and f2c_arg passes the temporary's data() pointer.  The
C callee writes into the temporary, which is destroyed at the end of the
C call expression -> the write is lost and the caller's array column is
C never updated.  In MITC_CONTRAVARIANT_BASIS the DUM1 scratch vector is
C hoisted to static storage so its write survives, but the three
C G_CONTRA(:,j) outputs are lost, leaving G_CONTRA garbage/zero ->
C wrong transformation matrix -> singular element stiffness matrix.
C
C Minimal repro: column slices of a 2D array as OUT args of a call.
      SUBROUTINE CROSS3 ( A, B, C )
      REAL(8) :: A(3), B(3), C(3)
      C(1) = A(2)*B(3) - A(3)*B(2)
      C(2) = A(3)*B(1) - A(1)*B(3)
      C(3) = A(1)*B(2) - A(2)*B(1)
      END

      PROGRAM GAP_COLUMN_SLICE_OUT_ARG
      REAL(8) :: G(3,3), GC(3,3)
      INTEGER I, J
      DO J = 1, 3
         DO I = 1, 3
            G(I,J) = DBLE(I + 3*(J-1))
         END DO
      END DO
      CALL CROSS3(G(:,2), G(:,3), GC(:,1))
      CALL CROSS3(G(:,3), G(:,1), GC(:,2))
      CALL CROSS3(G(:,1), G(:,2), GC(:,3))
      PRINT 100, ((GC(I,J), I = 1, 3), J = 1, 3)
 100  FORMAT (3F12.4)
      END
