c     Cray Pointer basic operations
c     Cray pointer: POINTER (ptr_var, pointee_var)
c     ptr_var holds an address, pointee_var accesses memory at that address
      program prog
      real arr(5)
      pointer (parr, arr_ref)
      pointer (parr2, arr2(3))

c     Basic pointer: point to existing array
      do i=1,5
        arr(i) = real(i * 10)
      enddo

c     Set pointer to address of arr
c     In Cray pointer, you typically use LOC() or MALLOC
c     Here we assign directly - in ifort, integer-to-pointer assignment works
      call get_loc(arr, parr)

c     Access via pointee
      write(6, '(5f6.1)') (arr_ref, i=1,5)   ! actually arr_ref is scalar...
c     Wait - arr_ref is a scalar pointee. Let's test differently.

c     Actually test with proper pointer assignment
c     In ifort: %LOC(arr) or just integer assignment
      parr2 = loc(arr(2))
      write(6, '(3f6.1)') arr2(1), arr2(2), arr2(3)

c     Modify through Cray pointer
      arr2(1) = 99.0
      write(6, '(5f6.1)') arr
      end

c     Helper to get address (ifort style)
      subroutine get_loc(var, ptr)
      real var(5)
      pointer (ptr, dummy)
      ptr = loc(var)
      end
