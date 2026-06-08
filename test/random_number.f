        program fortran_random
            implicit none
            real :: r
            ! call random_seed()      ! 初始化随机种子
            call random_number(r)   ! 生成 [0,1) 的随机数
            print *, "Fortran Random: ", r
        end program fortran_random