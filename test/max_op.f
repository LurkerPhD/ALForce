      program main
      
      real a,b
      a = 10
      b = 20
      c = max(a+20,b)
      print *,c
      end
      
      ! max min中存在运算符会导致fable转换失败，已修改cout代码