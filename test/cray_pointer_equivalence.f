c     Cray Pointer with EQUIVALENCE
c     The Cray pointer variable can overlap with other variables via EQUIVALENCE
      program prog
      real arr(6)
      integer raw_ptr
      real overlay(3)

c     EQUIVALENCE the Cray pointer variable with something else
      equivalence (raw_ptr, overlay)

c     Cray pointer declaration
      pointer (raw_ptr, pointee)
      dimension pointee(6)

c     Initialize array
      do i=1,6
        arr(i) = real(i * 10)
      enddo

c     Set pointer
      raw_ptr = loc(arr)

c     Access through Cray pointer
      write(6, '(6f6.1)') (pointee(i), i=1,6)

c     Now overlay(1:3) shares memory with raw_ptr!
c     This means overlay contains the address bits
c     Not typical to use, but happens in legacy code
      write(6, '(a)') 'EQUIVALENCE with Cray pointer variable tested'

c     More practical: EQUIVALENCE involving the pointee target
      real a1(4), a2(4)
      equivalence (a1(1), a2(1))

      pointer (p, ptee)
      dimension ptee(4)

      a1(1) = 1.0
      a1(2) = 2.0
      a2(3) = 3.0
      a2(4) = 4.0

      p = loc(a1)
      write(6, '(4f6.1)') (ptee(i), i=1,4)

c     Modify through pointer, observe via EQUIVALENCE'd name
      ptee(2) = 20.0
      write(6, '(4f6.1)') a2
      end
