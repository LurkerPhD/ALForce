        function method_max(a, b)
C NEEDS_FNO_AUTOMATIC
C this is a fortran77 comment line
C     this is a fortran77 comment line2
            ! this is explicit declaration
            implicit none
! this is method_max
            integer method_max, a, b
      ! this is logical switch
            if (a .lt. b) then
                method_max = b
            else
                method_max = a
            endif
            return
        end

      integer function method_add(a, b)
        ! this is method_add
C this is a fortran77 comment line3
        implicit none
        integer just_print, just_print2
        integer method_compart_largest, method_max
        real real_a, method_return, print_str
        integer a, b, c, temp_a
        character*(*) str
        method_add = a + b
        return
        entry method_return(real_a)
        method_return = real_a
        return
        entry just_print()
        just_print = 0
        print *, "hello"
        return
        entry just_print2
        just_print2 = 0
        print *, "world"
        return
        entry method_compart_largest(a, b, c)
        temp_a = method_max(a, b)
        method_compart_largest = method_max(temp_a, c)
        return
        entry print_str(str)
        print *, str
        return
      end

      program prog
        ! this is prog
        implicit none
        integer pa, pb, pc
        integer method_add, method_max
        integer just_print, just_print2
        integer method_compart_largest
        real pra, method_return, print_str,tmp
        character*6 pstr
        pa = 54
        pb = 26
        pc = method_add(pa, pb)
        pstr = "goodby"
        write(6, *) pc
        write(6, *) method_max(pa, pb)
        tmp =-83.98
        pra = method_return(tmp)
        write(6, *) pra
        pc = just_print()
        pc = just_print2()
        write(6, *) method_compart_largest(pa, pc, pa*pb)
        pc = print_str(pstr)
      end
