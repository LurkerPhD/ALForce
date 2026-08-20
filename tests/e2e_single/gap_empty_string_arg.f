C gap_empty_string_arg — CHARACTER(LEN=*) dummy receives '' (a zero-length
C string literal) as an actual argument.  src/abi/call_lowering.py
C _wrap_char_star_temp treats char_len==0 as an "unknown-length expression"
C and emits `auto _f2c_cat_N = ""` — a bare const char* — then lowers the
C argument as .data() with a hidden length of .size() on that same
C non-class object, so g++ rejects it (BUILD_FAIL).
C
C Fortran:   PASS (prints LEN= 0)
C deepf2c:   FAIL (BUILD_FAIL: request for member 'data'/'size' in
C            '_f2c_cat_N', which is of non-class type 'const char*')
      PROGRAM GAP_EMPTY_STRING_ARG
      CALL SUB1 ( '' )
      END

      SUBROUTINE SUB1 ( MSG )
      CHARACTER(LEN=*), INTENT(IN) :: MSG
      PRINT *, 'LEN=', LEN(MSG)
      END
