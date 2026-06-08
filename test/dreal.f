        program test_complex
            complex*16 :: z  ! 双精度复数 (实部, 虚部)
            real*8 :: re_z1
            real*8 :: re_z2
            ! dimension z(3.14159d0, 2.71828d0)
            z = (3.14159d0, 2.71828d0)

            ! 替换 dreal(z) 为 DBLE(z)
            re_z1 = DBLE(z)  ! 提取实部：3.14159d0，类型为 real*8
            re_z2 = dreal(z)  ! 提取实部：3.14159d0，类型为 real*8
            
            print *, "实部 = ", re_z1  ! 输出：3.141590000000000
            print *, "实部 = ", re_z2  ! 输出：3.141590000000000
        end program test_complex