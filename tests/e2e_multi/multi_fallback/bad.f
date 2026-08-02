c     Unconvertible Fortran file — uses syntax that DeepF2C
c     cannot parse. DeepF2C generates a fallback .h with
c     extern "C" declarations for its subroutines.
      subroutine write_msg()
      x = (1 + 2   ! unbalanced — parse failure
      print *, x
      end
