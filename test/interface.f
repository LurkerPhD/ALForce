      subroutine foo
        interface bar
        ! 这个interface写在这里但是不能起作用，会被fable裁剪掉，目前阶段只能支持到这里 wzc 20260519
        subroutine baz bind(c)
        end
        end interface
        print*, "foo"
        end
        
        program main
            call foo
        end