C     gap: FORMAT (15X,F11.4,20X,F11.4) repeat group line-wrap mismatch
C     Fortran output: both pairs on one line each
C     C++ output:     second pair splits 1.0000 / 0.0000 across two lines
C     
C     Root cause: FORMAT reversion in C++ runtime incorrectly
C     handles repeat groups, emitting a newline per data item
C     instead of per group.
      PROGRAM GAPFMT
      INTEGER K, L1, L2
      REAL TERAD, DM(2), WFRAC(2)
      
      K = 1
      L1 = 2
      L2 = 1
      TERAD = 0.0
      DM(1) = 0.0
      WFRAC(1) = 0.0
      DM(2) = 1.0
      WFRAC(2) = 0.0

      WRITE (*,410) K, L1, L2, TERAD,
     1     (DM(J), WFRAC(J), J=1,L1)

 410  FORMAT (//10X,'FRACTIONAL LOSS DISTRIBUTION CURVES FOR BLADE ',
     1       'CLASS',I2,I5,' POINTS GIVEN AT',I3,' RADIAL LOCATIONS', //
     2       10X,'FRACTION OF COMPUTING STATION LENGTH AT BLADE EXIT =',
     3       F7.4, //10X,'FRACTION OF MERIDIONAL CHORD',4X,
     4       'LOSS/LOSS AT TRAILING EDGE', //,(15X,F11.4,20X,F11.4))
      
      END
