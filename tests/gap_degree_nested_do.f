      PROGRAM GAP_DEGREE_NESTED_DO
C
C 最小案例：嵌套 DO 循环 + 算术 IF 跳转到外层循环终端标签
C 提炼自 NASTRAN-95 source/mis/degree.f
C
C 原 bug：generator.py 将 label_100 放在了 for 循环之前，
C 导致 goto label_100 从 i=1 重新开始循环（死循环）。
C 修复：label_100 放在循环体末尾（} 之前），goto 落空到
C       循环体结尾 → 自然进入下一次迭代。
C
      DIMENSION IDEG(10), JG(10)
      NN = 10
      MM = 5
C
C     初始化 JG，中间放一个哨兵值触发外层循环跳转
      DO 10 J=1,MM
         JG(J) = J
   10 CONTINUE
      JG(3) = 0
C
      DO 100 I=1,NN
         IDEG(I) = 0
         DO 20 J=1,MM
            IF (JG(J)) 100,100,50
   50       IDEG(I) = IDEG(I) + 1
   20    CONTINUE
  100 CONTINUE
C
      DO 200 I=1,NN
         WRITE(*,*) 'IDEG(', I, ') = ', IDEG(I)
  200 CONTINUE
      END
