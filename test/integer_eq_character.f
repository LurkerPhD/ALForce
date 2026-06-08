      program test_hollerith
      integer ndlnam(5)
      integer jj
      Character*8                      mrgnam

C     将字符 'DEQI' 存储到 ndlnam(3)
      ndlnam(1) = 4HABCD
      ndlnam(2) = 4HEFGH
      ndlnam(3) = 4HDEQI
      ndlnam(4) = 4H1234
      ndlnam(5) = 4HTUVW

C     遍历数组，查找是否有元素等于 'DEQI'
      do 10 jj = 1, 5
         if (ndlnam(jj) .eq. 4HDEQI) then
            print *, 'Found DEQI at position ', jj
         endif
10    continue

      do jj = 1, 5
            if (mrgnam.eq.'DEQATN'.and.ndlnam(jj).eq.4HDEQI) then
                  print *, '索引', jj, ': 条件满足'
            else
                  print *, '索引', jj, ': 条件不满足'
            end if
      end do

      end
