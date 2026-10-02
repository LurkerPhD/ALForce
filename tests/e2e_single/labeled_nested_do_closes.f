C 带标号的嵌套 DO 必须在 `140 END DO` 处真正闭合。
C
C 语料事实(edd 门禁 TEST 5: 8 个 svd driver 各 1260 处失败 = 全部失败的 70%)
C
C benchmarks/lapack/TESTING/EIG/ddrvbd.f 里有两个**结构完全相同、只差标号**的
C 嵌套循环。无标号那处转译正确, 带标号那处错误:
C
C     DO 140 J=1,N            DO J=1,N
C        DO 130 I=1,N            DO I=1,N
C           VTSAV(J,I) = A(I,J)     VTSAV(J,I) = A(I,J)
C 130    END DO                  END DO
C 140 END DO                   END DO
C     IF( IINFO.NE.0 ) ...    IF( IINFO.NE.0 ) ...   <- 正确版在循环外
C                                       ^ 错误版被吞进 DO 130 的循环体
C
C 判据: ACC 在循环**之后**加 1, 再连同 B 的对角元素一起打印。若闭合丢了,
C 那条 WRITE 会被吞进内层循环体 -> 打印行数不同 -> 与 gfortran 立即分开。
C 三段合成一个程序(标号两层 / 无标号两层 / 标号三层), 每段用自己的变量名,
C 循环形态逐字保留 —— 合并只改容器, 不改被判别的东西。
      PROGRAM P
      REAL A1(3,3), B1(3,3), A2(3,3), B2(3,3), A3(3,3,2), B3(3,3,2)
      INTEGER I, J, K
      REAL ACC
      A1 = 1.0
      B1 = 0.0
      A2 = 2.0
      B2 = 0.0
      A3 = 3.0
      B3 = 0.0

C     (1) 带标号的两层
      ACC = 0.0
      DO 140 J=1,3
         DO 130 I=1,3
            B1(J,I) = A1(I,J)
  130    END DO
  140 END DO
      ACC = ACC + 1.0
      WRITE(*,9100) ACC, B1(1,1), B1(2,2), B1(3,3)

C     (2) 无标号的两层(对照: 本来就对)
      ACC = 0.0
      DO J=1,3
         DO I=1,3
            B2(J,I) = A2(I,J)
         END DO
      END DO
      ACC = ACC + 1.0
      WRITE(*,9200) ACC, B2(1,1), B2(2,2), B2(3,3)

C     (3) 带标号的三层
      ACC = 0.0
      DO 200 K=1,2
         DO 190 J=1,3
            DO 180 I=1,3
               B3(I,J,K) = A3(I,J,K)
  180       END DO
  190    END DO
  200 END DO
      ACC = ACC + 1.0
      WRITE(*,9300) ACC, B3(1,1,1), B3(2,2,2), B3(3,3,2)
 9100 FORMAT(' LBL2  ',F6.1,3F6.1)
 9200 FORMAT(' NOLBL ',F6.1,3F6.1)
 9300 FORMAT(' LBL3  ',F6.1,3F6.1)
      END
