      PROGRAM a
        integer(kind=1) int_buf
        int_buf = 1
        int_buf = ieor(int_buf, z'1a')
        print *, int_buf
      END
