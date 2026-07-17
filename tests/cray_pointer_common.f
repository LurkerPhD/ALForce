c     Cray Pointer in COMMON block
c     Both the pointer variable and pointee can be in COMMON
      program prog
c     COMMON block containing a Cray pointer variable
      integer*8 cray_ptr
      real target_data(5)
      common /craycom/ cray_ptr, target_data

c     POINTER declaration - cray_ptr is the Cray pointer in COMMON
      pointer (cray_ptr, pointee_arr)
      dimension pointee_arr(5)

c     Initialize target data
      do i=1,5
        target_data(i) = real(i * 100)
      enddo

c     Set the Cray pointer to point to target_data
      cray_ptr = loc(target_data)

c     Access through Cray pointer
      write(6, '(5f7.1)') (pointee_arr(i), i=1,5)

c     Modify through pointer
      pointee_arr(3) = 999.0
      write(6, '(5f7.1)') target_data

c     Call subroutine that shares the COMMON
      call sub_use_cray()
      write(6, '(5f7.1)') target_data
      end

      subroutine sub_use_cray()
c     Same COMMON block, same Cray pointer arrangement
      integer*8 cray_ptr
      real target_data(5)
      common /craycom/ cray_ptr, target_data

      pointer (cray_ptr, pointee_arr)
      dimension pointee_arr(5)

c     Also can access / modify through pointer
      pointee_arr(1) = 111.0
      pointee_arr(5) = 555.0
      end
