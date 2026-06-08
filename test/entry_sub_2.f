      subroutine subi(i)
      save last_i
      save last_j
      last_i = i
      last_j = -i
      write(6, *) 'subi i:', i
      entry subc(i)
      last_i = last_i + 10
      last_j = last_j - 10
      i = last_i * last_j
      end

      program prog
      i = 1
      call subi(i)
      write(6, *) 'prog i:', i
      call subc(j)
      write(6, *) 'prog i:', i
      write(6, *) 'prog j:', j
      i = 2
      call subi(i)
      write(6, *) 'prog i:', i
      call subc(j)
      write(6, *) 'prog i:', i
      write(6, *) 'prog j:', j
      end
