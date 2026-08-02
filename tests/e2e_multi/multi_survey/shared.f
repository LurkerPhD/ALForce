c     Shared subroutines with COMMON /state/
      subroutine init_state()
      common /state/ count, name, debug_flag
      integer count
      character*8 name
      logical debug_flag
      count = 0
      name = 'default'
      debug_flag = .false.
      end

      subroutine set_state(c, n, d)
      common /state/ count, name, debug_flag
      integer count
      character*8 name
      character*8 n
      logical debug_flag
      count = c
      name = n
      debug_flag = d
      end

      subroutine print_state()
      common /state/ count, name, debug_flag
      integer count
      character*8 name
      logical debug_flag
      write(6, '(a,i4,a,a8,a,l1)') 'state: ', count, ' ', name, ' ', debug_flag
      end
