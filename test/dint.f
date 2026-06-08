        program dint_example
            implicit none
            real :: x
            real :: y
            integer(kind=8) :: i1, i2, i3, i4
            
            x = 3.7
            y = -2.3
            ! 使用 DINT（已过时，但仍可使用）
            i1 = DINT(x)  ! 结果：4（四舍五入为最接近的整数）
            i2 = DINT(y)  ! 结果：-2
            
            ! ! 使用 NINT（推荐写法，显式指定 KIND）
            ! i3 = NINT(x, KIND=8)  ! 等效于 DINT
            ! i4 = NINT(y, KIND=8)  ! 等效于 DINT
            
            print *, '原始值 x =', x
            print *, '原始值 y =', y
            print *, 'DINT(x) =', i1
            print *, 'DINT(y) =', i2
            ! print *, 'NINT(x, KIND=8) =', i3
            ! print *, 'NINT(y, KIND=8) =', i4
        end program dint_example