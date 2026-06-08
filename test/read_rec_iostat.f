      program prog
      dimension nums(2)
      open(15,file="test.txt")

      ! part 1
      read(11, rec=21, iostat=ios, err=15) num
   10 continue
      print*, 'file 12 end at 10, ios=', ios
   15 continue
      print*, 'file 12 err at 15, ios=', ios

      ! part 2
      read(12, iostat=ios, err=25, end=20) num
   20 continue
      print*, 'file 12 end at 20, ios=', ios
   25 continue
      print*, 'file 12 err at 25, ios=', ios

      ! part 3
      read(13, rec=23, iostat=ios, err=35) (nums(i), i=1,2)
   30 continue
      print*, 'file 13 end at 30, ios=', ios
   35 continue
      print*, 'file 13 err at 35, ios=', ios


      ! part 4
      read(14, iostat=ios, err=45, end=40) (nums(i), i=1,2)
   40 continue
      print*, 'file 14 end at 40, ios=', ios
   45 continue
      print*, 'file 14 err at 45, ios=', ios
      end
