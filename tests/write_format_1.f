        program main
        WRITE(*,100) 1
  100 FORMAT (//10X,'STATION',I3,'  FLOW-FIELD DESCRIPTION', /10X,
     1        34(1H*), //,'  STREAM      -----MESH-POINT COORDS------',
     2        3X,16(1H-),'V E L O C I T I E S,16(1H-)    RADIUS OF  ',
     3        'STREAMLINE   STATION',/,'  -LINE       RADIUS    X-COORD'
     4,       '    L-COORD   MERIDIONAL TANGENTIAL   AXIAL',6X,'RADIAL',
     5        4X,'TOTAL    CURVATURE SLOPE ANGLE LEAN ANGLE',/)

            
        WRITE(*,*) "==============================================="
        end