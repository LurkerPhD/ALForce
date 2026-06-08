        subroutine foo_mis(a)
        integer a
        print*, "foo_mis", a
        end subroutine

        subroutine bar_mis(a,b)
            integer a, b
            print*, "bar_mis", a, b
        end subroutine

        program main
        logical flag
        flag = .False.
        call foo_mis(1,2)
        if(flag)then
            ! 从不命中，命中的话fortran也会运行时报错，但应该可以通过编译
            call bar_mis(1)
        end if
        end program