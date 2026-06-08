      program prog
      INTEGER a
      REAL b
      CHARACTER*10 c
      a = 123
      b = 123.456
      c = 'Hello'
100   FORMAT(' ', I5)  ! 100是语句标号，将a变量用I5形式输出；' '前面放置空格，实际上可以不要
      WRITE(*,100) a

200   FORMAT(' ', F8.2)  ! 200是语句标号，将b变量用F8.2形式输出；' '前面放置空格，实际上可以不要
      WRITE(*,200) b

      WRITE(*,300) c
300   FORMAT(' ', A10)  ! 300是语句标号，将c变量用A10形式输出；' '前面放置空格，实际上可以不要        
      end
