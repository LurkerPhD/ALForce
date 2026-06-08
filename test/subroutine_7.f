      subroutine sub(num1, *, num2, *)
      if (num1+num2 .eq. 2) return 1
      if (num1 .eq. 3) return 2
      if (num1 .eq. 4) return 0
      if (num1 .eq. 5) return 3
      return
      end

      program prog
      do i=0,5
        call sub(i, *10, 1, *20)
        write(6, '(a)') 'regular'
        goto 30
   10   write(6, '(a)') 'goto 10'
        goto 30
   20   write(6, '(a)') 'goto 20'
   30   continue
      enddo
      do i=0,5
        call sub(i, *50, 1, *60)
        write(6, '(a)') 'regular2'
        goto 70
   50   write(6, '(a)') 'goto 10'
        goto 70
   60   write(6, '(a)') 'goto 20'
   70   continue
      enddo
      do i=0,5
        call sub(i, *80, 1, *90)
        write(6, '(a)') 'regular2'
        goto 100
   80   write(6, '(a)') 'goto 10'
        goto 100
   90   write(6, '(a)') 'goto 20'
  100   continue
      enddo
      end
