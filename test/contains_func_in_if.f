      subroutine foo(a)
        integer a,b

        b = 123
        if(a.eq.b)
     * print*, "wrong"
        if(func_name(111).eq.b)
     * print*, "correct"
        if(func_name(a).eq.b)
     * print*, "correct"
       return
       contains
       integer function func_name(aa)
       integer aa
        func_name = aa + 12
       end
       end

       program main
        call foo(111)
        end
