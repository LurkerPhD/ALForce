      program prog
c     ASSIGN statement and assigned GOTO
      assign 10 to label
      goto label
      write(6, '(a)') 'should not print'
10    write(6, '(a)') 'reached label 10'

c     Reassign label
      assign 20 to label
      goto label
      write(6, '(a)') 'should not print'
20    write(6, '(a)') 'reached label 20'

c     ASSIGN in conditional
      if (1 .eq. 1) then
        assign 30 to label
      else
        assign 40 to label
      endif
      goto label
30    write(6, '(a)') 'reached label 30'
      goto 99
40    write(6, '(a)') 'reached label 40'
99    continue

c     Multiple labels with ASSIGN
      assign 50 to lbl1
      assign 60 to lbl2
      goto lbl1
50    write(6, '(a)') 'lbl1 -> 50'
      goto lbl2
60    write(6, '(a)') 'lbl2 -> 60'
      end
