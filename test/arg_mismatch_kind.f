c     Argument mismatch: Different KIND / size
c     INTEGER*4 passed where INTEGER*8 expected, etc.
c     This is very common in ifort codebases with mixed precision.

      subroutine sub_i4(n)
      integer*4 n
      write(6, '(a,i12)') 'I4: ', n
      n = n + 1
      end

      subroutine sub_i8(n)
      integer*8 n
      write(6, '(a,i20)') 'I8: ', n
      n = n + 1000000
      end

      subroutine sub_r4(x)
      real*4 x
      write(6, '(a,f10.4)') 'R4: ', x
      end

      subroutine sub_r8(x)
      real*8 x
      write(6, '(a,f15.6)') 'R8: ', x
      end

      subroutine sub_mixed_kinds(a, b, n)
c     Expects (I4, R4, I4) but might get different
      integer*4 n
      real*4 a
      real*4 b
      write(6, '(a,2f10.4,i5)') 'MIX: ', a, b, n
      end

      program prog
      integer*4 i4val
      integer*8 i8val
      real*4 r4val
      real*8 r8val

      i4val = 42
      i8val = 99999999999
      r4val = 3.14
      r8val = 2.718281828d0

c     Pass REAL*4 where REAL*8 expected
c     (reads 8 bytes but only 4 were provided - adjacent memory!)
      write(6, '(a)') 'R4 passed where R8 expected:'
      call sub_r8(r4val)

c     Pass REAL*8 where REAL*4 expected
c     (only reads first 4 bytes of the 8-byte value)
      write(6, '(a)') 'R8 passed where R4 expected:'
      call sub_r4(r8val)

c     Pass INTEGER*8 where INTEGER*4 expected
c     (only reads first 4 bytes)
      write(6, '(a)') 'I8 passed where I4 expected:'
      call sub_i4(i8val)

c     Pass INTEGER*4 where INTEGER*8 expected
c     (reads 8 bytes, only 4 provided)
      write(6, '(a)') 'I4 passed where I8 expected:'
      call sub_i8(i4val)

c     Completely wrong order/types in call
      write(6, '(a)') 'Mixed wrong types:'
      call sub_mixed_kinds(r8val, i8val, i4val)
      end
