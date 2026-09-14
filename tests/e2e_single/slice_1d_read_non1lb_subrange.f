C gap_slice_1d_read_non1lb_subrange — rank-1 numeric section READS that round-12
C emitted as the BARE array (dropping the cutoff) or with a fabricated lo=1
C (dropping row 0 on a non-1-lb array):
C   WRITE B(:5) on B(0:9) must read rows 0..5 (round-12's slice({1,5}) dropped
C   row 0 — B(0) is set to a DISTINCT 5 so the row-0 drop changes the output);
C   WRITE B(5:) must print rows 5..9 (round-12 printed the whole array);
C   SUM(B(:5)) / SUM(B(5:)) must bind const arr& AND keep the cutoffs
C   (round-12: sum(b.slice(...)) — slice_proxy not accepted → CPP_BUILD_FAIL);
C   B(0:) / B(:) / A(1:) whole-extent reads keep the round-12 bare-array shape
C   (the +8s D4 regression made these .slice()); A(3::2) open-end strided read
C   = rows 3,5,7,9 (round-12 emitted bare a, printing the whole array).
C Systemic root #1 — shared rank-1 numeric section-read core.
      PROGRAM SLICE_1D_READ_NON1LB_SUBRANGE
      INTEGER A(9), B(0:9), I, K
      A = (/ (I*10, I = 1, 9) /)
      B = (/ (I, I = 0, 9) /)
      B(0) = 5
      K = 5
      WRITE(*,*) B(:K)
      WRITE(*,*) B(K:)
      PRINT *, SUM(B(:K))
      PRINT *, SUM(B(K:))
      WRITE(*,*) B(0:)
      WRITE(*,*) B(:)
      WRITE(*,*) A(1:)
      WRITE(*,*) A(3::2)
      END
