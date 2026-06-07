      subroutine sub(num, nums1, nums2)
      dimension nums1(2)
      dimension nums2(3, 4)
      write(6, '(i3)') num
      end

      program prog
      call sub(1, 2, 3)
      end
