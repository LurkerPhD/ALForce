C gap_multi_deallocate — DEALLOCATE with multiple targets must free every
C target, not just the first (audit 10.5-5: _lower_hir_deallocate lowered
C only stmt.names[0], leaking targets 2..N; ALLOCATE already looped).
C
C Fortran:   PASS (A and B both deallocated)
C deepf2c:   FAIL before fix (B's deallocate call was dropped -> B stays
C            allocated -> prints 'FAIL: still allocated')
      PROGRAM GAP_MULTI_DEALLOCATE
      REAL, ALLOCATABLE :: A(:), B(:)
      ALLOCATE (A(3), B(4))
      A = (/1.0, 2.0, 3.0/)
      B = (/10.0, 20.0, 30.0, 40.0/)
      DEALLOCATE (A, B)
      IF (ALLOCATED(A) .OR. ALLOCATED(B)) THEN
        PRINT *, 'FAIL: still allocated'
      ELSE
        PRINT *, 'PASS: both deallocated'
      ENDIF
      END
