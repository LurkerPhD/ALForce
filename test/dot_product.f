      program dot_product_example
      implicit none
      real :: a(3), b(3)  ! 定义两个三维向量
      real :: result
      
      ! 初始化向量值
      a = (/ 1.0, 2.0, 3.0 /)
      b = (/ 4.0, 5.0, 6.0 /)
      
      ! 计算点积
      result = DOT_PRODUCT(a, b)
      
      ! 输出结果
      print *, '向量 a =', a
      print *, '向量 b =', b
      print *, '点积结果 =', result
      
      ! 验证计算：1*4 + 2*5 + 3*6 = 4 + 10 + 18 = 32
      end program dot_product_example