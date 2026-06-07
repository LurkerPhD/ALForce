c     COMMON symbol naming across compilers
c     Different compilers use different symbol names for COMMON blocks.
c     This test verifies that the expected symbol names are produced.
c     The C++ side must use the matching symbol name.

c     Named COMMON: gfortran → comdata_  /  ifort Linux → comdata_
c     Blank COMMON: gfortran → __BLNK__  /  ifort → _BLNK__
c     (exact names depend on compiler version and flags)

      subroutine set_blank_common()
c     Blank (unnamed) COMMON
      common r1, r2, r3
      real r1, r2, r3
      r1 = 1.0
      r2 = 2.0
      r3 = 3.0
      end

      subroutine show_blank_common()
      common x1, x2, x3
      real x1, x2, x3
      write(6, '(a,3f6.1)') 'Blank COMMON: ', x1, x2, x3
      end

      subroutine set_named_common()
c     Named COMMON with underscores in the name (double-underscore issue)
      common /my_data_block/ a, b, c
      real a, b, c
      a = 10.0
      b = 20.0
      c = 30.0
      end

      subroutine show_named_common()
      common /my_data_block/ a, b, c
      real a, b, c
      write(6, '(a,3f6.1)') 'Named COMMON: ', a, b, c
      end

      subroutine set_named_underscore()
c     COMMON name with trailing underscore (important for gfortran)
      common /trailing_/ p, q
      real p, q
      p = 7.0
      q = 8.0
      end

      subroutine show_named_underscore()
      common /trailing_/ p, q
      real p, q
      write(6, '(a,2f6.1)') 'Trail COMMON: ', p, q
      end

      program test_common_symbols
      call set_blank_common()
      call show_blank_common()

      call set_named_common()
      call show_named_common()

      call set_named_underscore()
      call show_named_underscore()
      end
