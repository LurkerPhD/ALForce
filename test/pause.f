      program prog
      write(6, '(a)') 'Before PAUSE'
c     PAUSE statement - suspends execution until user response
c     In batch/automated environments, this is typically ignored
c     or treated as a no-op. For conversion: translate to a
c     diagnostic message + optional interactive prompt.
      pause 'Press Enter to continue...'
      write(6, '(a)') 'After PAUSE'
      end
