      PROGRAM P
C     A brace section must express the three open forms Fortran allows,
C     not a materialized lo:hi pair:
C         B(:)   whole dimension
C         B(:3)  head, lower bound elided
C         B(3:)  tail, upper bound elided
C     Fortran 2018 9.5.3.3: subscript-triplet := [s] : [s] [ : stride],
C     both bounds optional.  The elided bound is the ARRAY'S OWN lbound /
C     ubound (not 1), which matters for a non-1 lower bound below.
C     Regression this pins: a `0` sentinel for "elided" is WRONG, because 0
C     is a legal subscript when lbound <= 0 -- Z(-5:0) has 6 elements, not
C     the whole array.
      INTEGER I
      REAL*8 B(10), C(10)
      REAL*8 Z(-5:5)
C     (a) whole dimension
      DO I = 1, 10
        B(I) = I * 1.0D0
      ENDDO
      C = 0.0D0
      C(:) = B(:)
      WRITE (*,'(1H[,10F5.1,1H])') (C(I), I = 1, 10)
C     (b) head: B(:3)
      C = 0.0D0
      C(:3) = B(:3)
      WRITE (*,'(1H[,10F5.1,1H])') (C(I), I = 1, 10)
C     (c) tail: B(3:)
      C = 0.0D0
      C(3:) = B(3:)
      WRITE (*,'(1H[,10F5.1,1H])') (C(I), I = 1, 10)
C     (d) non-1 lower bound: the elided bound is Z's OWN lbound (0 here),
C     and Z(-5:0) is a legal 6-element section -- the case a 0 sentinel
C     gets wrong.
      DO I = -5, 5
        Z(I) = (I + 100) * 1.0D0
      ENDDO
      WRITE (*,'(1H[,6F6.1,1H])') Z(-5:0)
      WRITE (*,'(1H[,11F7.1,1H])') Z(:)
      WRITE (*,'(1H[,4F6.1,1H])') Z(:-2)
      WRITE (*,'(1H[,3F6.1,1H])') Z(3:)
      END
