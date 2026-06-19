c     Main program — converted to C++.
c     Calls set_data() and display() that share COMMON /data/.
      program main
      call set_data()
      call display()
      write(6, '(a)') 'done'
      end
