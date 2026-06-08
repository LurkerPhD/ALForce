module header_mod
    integer, public, parameter:: a = 3
    integer :: b
    data b/23/

    public 

    public foo1, foo2
    
    contains
    subroutine foo1(a)
    integer a
    
    print*,'foo1', a
    end
    subroutine foo2(a)
    integer a
    
    print*,'foo2', a
    end
    end
    
    program main
    use header_mod
    implicit none
    
    call foo1(a)
    call foo2(b)
    end