        subroutine foo
            call bar
            contains
            subroutine bar
                print*, "bar in foo"
            end
        end
        subroutine baz
            call bar
            contains
            subroutine bar
                print*, "bar in baz"
            end
        end

        program main
            call foo
            call baz
        end