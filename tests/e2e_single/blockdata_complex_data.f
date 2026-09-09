C Runnable BLOCK DATA initializing COMPLEX and DOUBLE COMPLEX COMMON members
C from (re,im) DATA literals, read back by a PROGRAM in the same file.
C
C Regression for audit round-15 F-1: blockdata's init_value_expr rendered the
C DATA complex literal (a two-element HIR value) as a Python repr into the
C generated C++, so the C++ did not compile.  The member type must key the
C runtime complex constructor: COMPLEX -> f2c_complex, DOUBLE COMPLEX ->
C f2c_dcomplex, real/imag from the two value parts.
C
C Expected gfortran output:
C   (  1.000000    ,  2.000000    )
C   (  1.0000000000000000    ,  2.0000000000000000    )
      BLOCK DATA
      COMPLEX C
      DOUBLE COMPLEX DC
      COMMON /CBZC/ C, DC
      DATA C/(1.0,2.0)/, DC/(1.0D0,2.0D0)/
      END
      PROGRAM MAIN
      COMPLEX C
      DOUBLE COMPLEX DC
      COMMON /CBZC/ C, DC
      WRITE(*,*) C
      WRITE(*,*) DC
      END
