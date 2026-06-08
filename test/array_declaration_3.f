      function func1(a)
        integer a(2, *)
        integer b(2,2)
        func1 = 0
        a(1,1) = -87
        a(1,2) = 98
        b = 27
        a(1,2) = b(1,1)
        ! a(2, 66) = 66;
        ! print*, 'a(2,66)的值为：', a(2, 66)
        ! 打印数组的内容
        do i = 1, 2
            do j = 1, 2
                print*, 'a元素', i,',',j, '的值为：', a(i,j)
            end do
        end do
        ! 打印数组的内容
        do i = 1, 2
            do j = 1, 2
                print*, 'b元素', i,',',j, '的值为：', b(i,j)
            end do
        end do
        ! a = b
        ! do i = 1, 2
        !     do j = 1, 2
        !         print*, 'a元素', i,',',j, '的值为：', a(i,j)
        !     end do
        ! end do
        return
      end

      program prog
        integer ac(2, 2), bc(2, 8), res
        ac = 45
        bc = -56
        res = func1(ac)
        res = func1(bc)
      end
