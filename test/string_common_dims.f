      program prog
      character strings*10
      common /com/ strings(2)

      strings(1) = 'Hello'
      strings(2) = 'World'
      write(6, '(a)') strings(1)
      write(6, '(a)') strings(2)

c     验证 COMMON 中的数组索引正确
      strings(1) = 'Foo'
      strings(2) = 'Bar'
      write(6, '(2a)') strings(1), strings(2)
      end
