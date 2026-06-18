c     Main program: calls file A to set, file B to show
c     Verifies COMMON /scr/ is shared despite different member names
      program main
      call set_values()
      call show_values()
      write(6, '(a)') 'multi_common done'
      end
