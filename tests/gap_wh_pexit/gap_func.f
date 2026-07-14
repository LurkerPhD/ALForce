C gap_wh_pexit/gap_func.f — defines DUMMY subroutine with ENTRY LINK
C Source: benchmarks/NASTRAN-95/source/mds/dummy.f
C
C LINK is an ENTRY point in subroutine DUMMY (not a separate FUNCTION).
C deepf2c generates gap_func.h with "f2c_integer link_(void*, void*, void*)"
C as the ABI wrapper for this ENTRY point.
C When gap_call.h includes this header and gap_call.cpp has a conflicting
C "extern void link_(void*, void*, void*)" (because _count_call_args
C misses calls inside IF bodies and _func_ret_types doesn't have ENTRY types),
C the build fails.
C
C gfortran: OK (compiles with driver.f and gap_call.f)
C deepf2c:  FAIL (BUILD_FAIL — conflicting C function types for LINK)
C
      SUBROUTINE DUMMY
      WRITE(*,*) 'DUMMY CALLED'
      GO TO 100
      ENTRY LINK (I, J, K)
      WRITE(*,*) 'LINK CALLED:', I, J, K
  100 RETURN
      END
