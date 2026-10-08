c     A labelled DO may spell the leading comma of its loop-control:
c     "DO 5, I = 1, N" is the same statement as "DO 5 I = 1, N", and
c     "DO 10, WHILE (L)" the same as "DO 10 WHILE (L)"
c     (F2018 R820 loop-control is "[,] do-variable = ..." / "[,] WHILE (...)").
      program do_label_comma
      integer i, s, r, w
      s = 0
      do 5, i = 1, 4
         s = s + i
 5    continue
c     The same comma with an explicit step.
      r = 0
      do 10, i = 4, 1, -1
         r = r + i
 10   continue
c     The same comma before a WHILE loop-control.
      i = 0
      w = 0
      do 20, while (i .lt. 3)
         i = i + 1
         w = w + i
 20   continue
      write(6,'(a,i4)') 'sum = ', s
      write(6,'(a,i4)') 'rev = ', r
      write(6,'(a,i4)') 'wdo = ', w
      end
