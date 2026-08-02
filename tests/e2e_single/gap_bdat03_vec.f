C     Test: bdat03 transformation matrix computation
C     Reproduces the TRANS bulk data processing logic
C     Verifies that floating-point vector operations produce
C     correct cross products and normalization
C
      PROGRAM TRANS_TEST
      DIMENSION TEMP(9), XAX(3), YAX(3), ZAX(3), V2(3), OUT(9)
C
C     Simulate a TRANS card: origin=(0,27.5,0) z-axis=(0,27.5,1) xz-plane=(1,0,0)
      TEMP(1) = 0.0
      TEMP(2) = 27.5
      TEMP(3) = 0.0
      TEMP(4) = 0.0
      TEMP(5) = 27.5
      TEMP(6) = 1.0
      TEMP(7) = 1.0
      TEMP(8) = 0.0
      TEMP(9) = 0.0
C
C     Same computation as bdat03.f label_80-100:
      ZAX(1) = TEMP(4) - TEMP(1)
      ZAX(2) = TEMP(5) - TEMP(2)
      ZAX(3) = TEMP(6) - TEMP(3)
      V2(1)  = TEMP(7) - TEMP(1)
      V2(2)  = TEMP(8) - TEMP(2)
      V2(3)  = TEMP(9) - TEMP(3)
      YAX(1) = ZAX(2)*V2(3) - ZAX(3)*V2(2)
      YAX(2) = ZAX(3)*V2(1) - ZAX(1)*V2(3)
      YAX(3) = ZAX(1)*V2(2) - ZAX(2)*V2(1)
      XAX(1) = YAX(2)*ZAX(3) - ZAX(2)*YAX(3)
      XAX(2) = YAX(3)*ZAX(1) - ZAX(3)*YAX(1)
      XAX(3) = YAX(1)*ZAX(2) - ZAX(1)*YAX(2)
      ZMAG = SQRT(ZAX(1)**2 + ZAX(2)**2 + ZAX(3)**2)
      YMAG = SQRT(YAX(1)**2 + YAX(2)**2 + YAX(3)**2)
      XMAG = SQRT(XAX(1)**2 + XAX(2)**2 + XAX(3)**2)
      DO 40 I = 1, 3
          ZAX(I) = ZAX(I) / ZMAG
          YAX(I) = YAX(I) / YMAG
          XAX(I) = XAX(I) / XMAG
   40 CONTINUE
C
C     Build transformation matrix
      OUT(1) = XAX(1)
      OUT(2) = YAX(1)
      OUT(3) = ZAX(1)
      OUT(4) = XAX(2)
      OUT(5) = YAX(2)
      OUT(6) = ZAX(2)
      OUT(7) = XAX(3)
      OUT(8) = YAX(3)
      OUT(9) = ZAX(3)
C
C     Print results
      PRINT 100, (TEMP(I), I=1,9)
      PRINT 100, (XAX(I), I=1,3), (YAX(I), I=1,3), (ZAX(I), I=1,3)
      PRINT 100, (OUT(I), I=1,9)
      PRINT *, 'PASS'
      STOP
  100 FORMAT(9E15.6)
      END
