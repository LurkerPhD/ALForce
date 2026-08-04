C gap_alg29 — unit 2: big COMMON /ZZZZZZ/ + small COMMON /SMALL/
C Converted to C++, #includes common_blocks.h → another 1.2 GB weak
C copy plus a weak copy of small_ (referenced via PC32 in fill2.cpp).
      SUBROUTINE FILL2(N)
      COMMON /ZZZZZZ/ B(150000000)
      DOUBLE PRECISION B
      COMMON /SMALL/ S(2)
      INTEGER S
      S(2) = N
      B(1) = DBLE(N) * 3.0D0
      IF (B(1) .EQ. 27.0D0 .AND. S(2) .EQ. 9) THEN
         WRITE(*,*) 'FILL2 OK ', B(1)
      ELSE
         WRITE(*,*) 'FILL2 FAIL ', B(1), S(2)
      ENDIF
      RETURN
      END
