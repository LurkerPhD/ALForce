
      program tmp
        integer p1,pp,p2
        parameter (block_p=200)
        do p1 = block_p+1, pp, block_p
            p2 = p1 + block_p - 1
          end do
      end program tmp