      subroutine bar(ptr)
        integer ptr
        ptr = malloc(10 * 4)
      end
      subroutine foo
        INTEGER  A, B, C
        INTEGER*8 XNSTRNPTRS(2)
        POINTER ( DYNWORKOFF0PTR, A(*) )
        POINTER ( DYNWORKOFF4PTR, B(*) )
        POINTER ( DYNWORKOFF4PTR, C(*) )
  
        EQUIVALENCE ( XNSTRNPTRS(  1), DYNWORKOFF0PTR )
        EQUIVALENCE ( XNSTRNPTRS(  2), DYNWORKOFF4PTR )
  
        call bar(XNSTRNPTRS(1))
        XNSTRNPTRS(2) = XNSTRNPTRS(1) + 4
        print*, XNSTRNPTRS(1) - XNSTRNPTRS(1)
        print*, XNSTRNPTRS(2) - XNSTRNPTRS(1)
        print*, DYNWORKOFF0PTR - XNSTRNPTRS(1)
        print*, DYNWORKOFF4PTR - XNSTRNPTRS(1)
  
        print*, LOC(A) - XNSTRNPTRS(1)
        print*, LOC(A(2)) - XNSTRNPTRS(1)
  
        print*, LOC(B) - XNSTRNPTRS(1)
        print*, LOC(B(2)) - XNSTRNPTRS(1)

        print*, LOC(C) - XNSTRNPTRS(1)
        print*, LOC(C(2)) - XNSTRNPTRS(1)
        
      end subroutine

      program main
        call foo
      end program