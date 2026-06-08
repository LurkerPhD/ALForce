      ! 四种情况
      ! 1. 字符串变量
      ! 2. 字符串字面量
      ! 3. 字符串切片
      ! 4. 字符串的数组
      subroutine foo(aa, bb)
        character*10 aa
        character*5 bb
        print*,aa, "|",bb, "|"
      end

      program main
        character*10 a
        character*5 b
        a = "hellowor"
        b = "agai"
        call foo(a, b)
        end