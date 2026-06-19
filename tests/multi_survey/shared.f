c     Shared subroutines with COMMON /state/
      block data shared_init
      common /state/ count, name, debug_flag
      integer count
      character*8 name
      logical debug_flag
      data count /0/
      data name /'default'/
      data debug_flag /.false./
      end

      subroutine set_state(c, n, d)
      common /state/ count, name, debug_flag
      integer count
      character*8 name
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
