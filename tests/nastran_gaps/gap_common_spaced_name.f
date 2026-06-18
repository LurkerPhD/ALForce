C gap_common_spaced_name.f — Minimal test: COMMON block name with spaces
C ifort compiles this; deepf2c fails
C Fortran ignores spaces in names: 'L15 L8' == 'L15L8'
      SUBROUTINE TEST_COMMON_SPACE
      COMMON /L15 L8/ L15, L8, L13
      L15 = 1
      L8 = 2
      L13 = 3
      PRINT *, L15, L8, L13
      RETURN
      END
