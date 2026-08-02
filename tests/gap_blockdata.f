      BLOCK DATA GAPBD
      COMMON /GAPCM/ A, B, C
      DATA A /1/, B /2/, C /3/
      END

      PROGRAM MAIN
      COMMON /GAPCM/ A, B, C
      WRITE (*,*) 'A=', A, 'B=', B, 'C=', C
      END
