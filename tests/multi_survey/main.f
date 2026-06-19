c     Main program: uses calc_mod module and calls shared subroutines
      program main
      use calc_mod
      implicit none
      double precision :: r, area
      common /state/ count, name, debug_flag
      integer count
      character*8 name
      logical debug_flag

      call init_params()
      r = 2.0d0
      area = circle_area(r)
      write(6, '(a,f10.6)') 'area: ', area

      call set_state(42, 'test', .true.)
      call print_state()
      end
