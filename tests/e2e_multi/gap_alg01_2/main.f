C gap_alg01_2/main.f — driver: exercise the no-COMMON spline unit and
C the COMMON-bearing unit; deterministic stdout for run comparison.
      PROGRAM MAIN
      REAL XDATA(5), YDATA(5), XIN(4), YOUT(4), SLOPE(4)
      INTEGER I
      DATA XDATA /0.0, 1.0, 2.0, 4.0, 8.0/
      DATA YDATA /0.0, 1.0, 0.5, 2.0, 3.0/
      DATA XIN /1.5, 3.0, -1.0, 9.0/
      CALL ALG01_NOCM(XDATA,YDATA,5,XIN,YOUT,SLOPE,4,0,0)
      DO I=1,4
         WRITE(*,'(I3,2F16.8)') I, XIN(I), YOUT(I)
      END DO
      CALL ALG01_NOCM(XDATA,YDATA,5,XIN,YOUT,SLOPE,4,0,1)
      DO I=1,4
         WRITE(*,'(I3,2F16.8)') I, XIN(I), SLOPE(I)
      END DO
      CALL CM_SRC(X)
      WRITE(*,'(A,F16.8)') 'CM_SRC X =', X
      END
