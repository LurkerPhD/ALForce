C The COMPLEX sibling of blockdata_param_data.f: the BLOCK DATA DATA value
C is a whole COMPLEX named constant, so the value reaches the blockdata
C value path as a single identifier rather than as a (re,im) literal list —
C it must be emitted as the parameter symbol reference, exactly like the
C local DATA path does (audit round-17 F-1).
C
C Expected gfortran output:
C              (1.00000000,2.00000000)
      BLOCK DATA BDPCZ
      COMPLEX C
      COMPLEX Z
      PARAMETER (Z=(1.0,2.0))
      COMMON /CBPCZ/ C
      DATA C /Z/
      END
      PROGRAM MAIN
      COMPLEX C
      COMMON /CBPCZ/ C
      WRITE(*,*) C
      END
