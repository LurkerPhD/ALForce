      subroutine foo
        integer a
        goto 100

        entry bar(*, *, a)
        print*, "bar", a
        return a

 100    print*, "foo"
        return
        end

        program main
            call foo
            call bar(*200,*300,1)
200     print*, "200 correct"
        goto 350
300     print*, "300 wrong"
350         call bar(*400,*500,2)
400     print*, "401 wrong"
500     print*, "500 correct"
550     continue
        end