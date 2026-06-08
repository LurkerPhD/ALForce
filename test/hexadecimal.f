      program prog
      dimension nums(2), nums2(2)
      data nums /x'fe', x'dcba'/
      data nums2 /'fe'x, 'dcba'x/
      write(6, *) x'A'
      write(6, *) x'AB'
      write(6, *) x'ABC'
      write(6, *) x'ABCD'
      write(6, *) x'7FFFFFFF'
      write(6, *) nums
      write(6, *) 'A'x
      write(6, *) 'AB'x
      write(6, *) 'ABC'x
      write(6, *) 'ABCD'x
      write(6, *) '7FFFFFFF'x
      write(6, *) nums2
      end
