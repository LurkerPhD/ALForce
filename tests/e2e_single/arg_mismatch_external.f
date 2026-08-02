c     Argument mismatch: EXTERNAL / function type mismatch
c     The caller declares a function as EXTERNAL with one signature
c     but the actual function has a different signature.
c     ifort does not check this without INTERFACE blocks.

c     Real function - but caller might think it's INTEGER
      real function real_func(x)
      real x
      real_func = x * 2.0
      end

c     Integer function
      integer function int_func(n)
      integer n
      int_func = n * 3
      end

c     Function with 2 args
      real function two_arg_func(a, b)
      real a, b
      two_arg_func = a + b
      end

      program prog
c     Deliberately wrong type declaration (common in legacy code)
c     Declare real_func as INTEGER (type mismatch)
      integer real_func
      external real_func

c     Declare int_func as REAL (type mismatch)
      real int_func
      external int_func

c     Call real_func - it returns REAL but we declared it INTEGER
c     The bits are reinterpreted
      write(6, '(a)') '--- REAL function declared as INTEGER ---'
      iresult = real_func(3.0)
      write(6, '(a,i10)') 'result as int: ', iresult

c     Call int_func - it returns INTEGER but we declared it REAL
      write(6, '(a)') '--- INTEGER function declared as REAL ---'
      rresult = int_func(7)
      write(6, '(a,f10.2)') 'result as real: ', rresult

c     Call with wrong number of args (implicit interface)
c     two_arg_func expects 2 args, we pass 1
      write(6, '(a)') '--- EXTERNAL with wrong arg count ---'
      rresult = two_arg_func(5.0)
      write(6, '(a,f10.2)') 'result: ', rresult
      end
