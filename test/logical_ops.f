      program prog
      logical a
      logical b
      logical c
      a = .true.
      b = .false.
      c = a .or. b
      write(6, '(l1)') c
      c = a .and. b
      write(6, '(l1)') c
      end
