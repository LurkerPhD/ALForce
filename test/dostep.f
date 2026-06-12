
      program tmp
        integer p1,p2
        parameter (block_p=200, pp=1000)
        do p1 = block_p+1, pp, block_p
            p2 = p1 + block_p - 1
            print*, p1, p2
          end do
      end program tmp