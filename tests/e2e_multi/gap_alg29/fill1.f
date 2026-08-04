C gap_alg29 — unit 1: big COMMON /ZZZZZZ/ + small COMMON /SMALL/
C Converted to C++, #includes common_blocks.h → one 1.2 GB weak copy
C of zzzzzz_ plus a weak copy of small_.  The linker places the small
C COMMON symbol at the END of .bss (large symbols first); with two
C 1.2 GB weak copies the tail crosses 2^31, so the PC32 reference to
C small_ from fill1.cpp overflows — reproducing the NASTRAN link
C failure against condas_/unpakx_/packx_.
      SUBROUTINE FILL1(N)
      COMMON /ZZZZZZ/ A(150000000)
      DOUBLE PRECISION A
      COMMON /SMALL/ S(2)
      INTEGER S
      S(1) = N
      A(1) = DBLE(N) * 2.0D0
      IF (A(1) .EQ. 14.0D0 .AND. S(1) .EQ. 7) THEN
         WRITE(*,*) 'FILL1 OK ', A(1)
      ELSE
         WRITE(*,*) 'FILL1 FAIL ', A(1), S(1)
      ENDIF
      RETURN
      END
