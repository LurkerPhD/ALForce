        program type_conversion_example
            implicit none
            integer :: i
            real :: r
            double precision :: d1, d2
            

            i = 42
            r = 3.14
            ! 使用 DFLOAT（已过时，但仍可使用）
            d1 = DFLOAT(i)  ! 将整数转换为双精度
            
            ! ! 使用 DBLE（推荐写法）
            ! d2 = DBLE(r)    ! 将单精度浮点数转换为双精度
            
            print *, '整数 i =', i
            print *, '单精度 r =', r
            print *, 'DFLOAT(i) =', d1
            ! print *, 'DBLE(r) =', d2
        end program type_conversion_example