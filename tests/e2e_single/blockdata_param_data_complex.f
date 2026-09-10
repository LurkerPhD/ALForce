C The COMPLEX sibling of blockdata_param_data.f: the BLOCK DATA DATA value
C is a whole COMPLEX named constant, so the value reaches the blockdata
C value path as a single identifier rather than as a (re,im) literal list —
C it must be folded to the constant's value (audit round-17 F-1).  A symbol
C reference would read zero: the BLOCK DATA constructor runs before this
C translation unit's dynamic initialization and f2c_complex is not a
C literal type.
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
