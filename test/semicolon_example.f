      PROGRAM array_demo
      INTEGER num
      PARAMETER (num = 100)
      INTEGER test1(num), test2(num)

      INTEGER i
      DO 10 i = 1, num
         test2(i) = i * 2
   10 CONTINUE

      test1(13) = test2(17);

      PRINT *, 'test2(17) = ', test2(17)
      PRINT *, 'test1(13) = ', test1(13)

      END
