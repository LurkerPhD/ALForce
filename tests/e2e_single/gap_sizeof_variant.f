      program test_sizeof_var
      implicit none
      integer int_var
      real real_var
      int_var = 4
      real_var = 1.5
      print *, 'Size of int: ', SIZEOF(int_var), ' bytes'
      print *, 'Long string pushes past the eighty column record ', 
     *'limit for list directed output now ', SIZEOF(int_var), ' tail'
      print *, 'Size of real: ', SIZEOF(real_var), ' bytes'
      end program test_sizeof_var
