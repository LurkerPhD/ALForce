      program prog
c     DATA statement with implied-DO loop
      dimension nums(5)
      character*1 letters(5)
c     Implied-DO in DATA: (nums(i), i=1,5)
      data (nums(i), i=1,5) /10, 20, 30, 40, 50/
c     Another implied-DO
      data nums2(1), nums2(2), (nums2(i), i=3,4), nums2(5)
     &       /1, 2, 3, 4, 5/
c     Character array with implied-DO
      data (letters(i), i=1,5) /'a', 'b', 'c', 'd', 'e'/

      dimension nums2(5)
      do i=1,5
        write(6, '(i3, 1x, a1)') nums(i), letters(i)
      enddo
      write(6, *) nums2
      end
