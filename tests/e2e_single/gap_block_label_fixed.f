c     gap: block-body labeled statements must keep their GOTO target
      program prog
      integer i
      i = 0
      if (i .eq. 0) then
 10   i = i + 1
      if (i .lt. 3) goto 10
      endif
      print *, i
      end
