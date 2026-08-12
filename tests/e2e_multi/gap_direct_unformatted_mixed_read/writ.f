C writ.f — 对应 NASTRAN DSWRIT: 写 3 条记录, 不 CLOSE (模拟持久 POOL)
C BUFF(8): i4 下 32 字节 / i8 下 64 字节 — 均 ≤ RECL=64 字节 (gfortran
C UNFORMATTED RECL 单位为字节, docs/compatibility.md §5; 与
C gap_direct_unf_fortran_read_size_zero 的 BUF(8) 适配模式一致).
      SUBROUTINE WRIT
      INTEGER BUFF(8), I
      DO I = 1, 8
          BUFF(I) = I
      END DO
      WRITE (22, REC=1) BUFF
      DO I = 1, 8
          BUFF(I) = I + 100
      END DO
      WRITE (22, REC=2) BUFF
      DO I = 1, 8
          BUFF(I) = I + 200
      END DO
      WRITE (22, REC=3) BUFF
      RETURN
      END
