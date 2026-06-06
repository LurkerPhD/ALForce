      program prog
c     Statement function: f(x) = x*x + 1
      f(x) = x*x + 1.0
c     Statement function with multiple args
      g(a, b) = a*a + b*b
c     Statement function using another statement function
      h(x) = f(x) + g(x, x+1.0)

      write(6, '(f5.1)') f(2.0)
      write(6, '(f5.1)') g(3.0, 4.0)
      write(6, '(f5.1)') h(1.0)

c     Statement function with INTEGER args
      isum(i, j) = i + j
      write(6, '(i3)') isum(10, 20)

c     Statement function with type conversion
      dbl(x) = dble(x) * 2.0d0
      write(6, '(f5.1)') dbl(3.0)

      end
