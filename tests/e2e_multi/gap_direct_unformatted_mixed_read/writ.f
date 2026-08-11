C writ.f — 对应 NASTRAN DSWRIT: 写 3 条记录, 不 CLOSE (模拟持久 POOL)
      SUBROUTINE WRIT
      INTEGER BUFF(16), I
      DO I = 1, 16
          BUFF(I) = I
      END DO
      WRITE (22, REC=1) BUFF
      DO I = 1, 16
          BUFF(I) = I + 100
      END DO
      WRITE (22, REC=2) BUFF
      DO I = 1, 16
          BUFF(I) = I + 200
      END DO
      WRITE (22, REC=3) BUFF
      RETURN
      END
