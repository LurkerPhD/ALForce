c     Cray Pointer with EQUIVALENCE
c     Test EQUIVALENCE of pointee targets with Cray pointers
      program prog
      real arr(6)
      integer*8 raw_ptr, p
      real a1(4), a2(4)
      dimension pointee(6)
      dimension ptee(4)

c     EQUIVALENCE involving the pointee target
      equivalence (a1(1), a2(1))

c     Cray pointer declaration
      pointer (raw_ptr, pointee)
      pointer (p, ptee)

c     Initialize array
      do i=1,6
        arr(i) = real(i * 10)
      enddo

c     Set pointer
      raw_ptr = loc(arr)

c     Access through Cray pointer
      write(6, '(6f6.1)') (pointee(i), i=1,6)

c     Test EQUIVALENCE with Cray pointer pointee targets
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
