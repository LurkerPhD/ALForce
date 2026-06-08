            program vector_difference
            implicit none
            real*8 :: pont(3,4)
            real*8 :: a(3)
            integer :: i, j

            ! 使用循环初始化pont数组
            ! 第一列
            pont(1,1) = 1.0d0
            pont(2,1) = 2.0d0
            pont(3,1) = 3.0d0

            ! 第二列
            pont(1,2) = 4.0d0
            pont(2,2) = 5.0d0
            pont(3,2) = 6.0d0

            ! 第三列
            pont(1,3) = 7.0d0
            pont(2,3) = 8.0d0
            pont(3,3) = 9.0d0

            ! 第四列
            pont(1,4) = 10.0d0
            pont(2,4) = 11.0d0
            pont(3,4) = 12.0d0

            ! 计算向量差
            a(1:3) = pont(1:3,2) - pont(1:3,1)

            ! 输出结果
            print *, '点1坐标:', pont(1,1), pont(2,1), pont(3,1)
            print *, '点2坐标:', pont(1,2), pont(2,2), pont(3,2)
            print *, '向量差a = 点2 - 点1:', a(1), a(2), a(3)
            end program vector_difference


! program prog
      ! implicit none
      ! real*8 pont
      ! real*8 a
      ! dimension a(3)
      ! dimension pont(3,4)

   
      ! a(1:3)=pont(1:3,2)-pont(1:3,1)
      ! end
