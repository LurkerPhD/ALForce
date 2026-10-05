C gap_wh_semdbd.f — Source: benchmarks/NASTRAN-95/source/bd/semdbd.f
C Prod cycle: semdbd/bd  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C alforce:   FAIL (const char* → char assignment in BLOCK DATA CHARACTER init)
C Root cause: BLOCK DATA init generates *reinterpret_cast<char*>(ptr) = string
C             instead of using f2c::fstring<N> or memcpy for CHARACTER DATA.
      BLOCK DATA INIT_SEMDBD
      CHARACTER UFM*23, UWM*25, UIM*29
      COMMON /XMSSG/ UFM, UWM, UIM
      DATA UFM / '0*** USER FATAL MESSAGE'      /
      DATA UWM / '0*** USER WARNING MESSAGE'    /
      DATA UIM / '0*** USER INFORMATION MESSAGE'/
      END

      PROGRAM GAP_WH_SEMDBD
      CHARACTER UFM*23, UWM*25, UIM*29
      COMMON /XMSSG/ UFM, UWM, UIM
      PRINT *, UFM
      PRINT *, UWM
      PRINT *, UIM
      END
