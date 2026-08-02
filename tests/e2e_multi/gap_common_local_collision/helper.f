      SUBROUTINE FILL
C     Declares /BLANK/ with member RAZZ and stores 1.5 there.
C     main.f declares the same /BLANK/ block with a different member
C     list (BOV), which is legal Fortran: each unit names only the
C     members it uses.
      COMMON /BLANK/ RAZZ
      RAZZ = 1.5
      RETURN
      END
