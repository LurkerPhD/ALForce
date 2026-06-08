      PROGRAM SUM_DEMO
      REAL A(5)
      REAL TOTAL
      
      ! 初始化数组
      DATA A /1.0, 2.5, 3.7, 4.2, 5.9/
      
      ! 使用 SUM 函数计算总和
      TOTAL = SUM(A)
      
      ! 输出结果
      WRITE(*,10) '数组元素总和 =', TOTAL
10    FORMAT(A, F8.2)
      
      END