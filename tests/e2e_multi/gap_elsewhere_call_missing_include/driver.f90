! Driver — native Fortran entry point.  ROW=1 takes the WHERE-only path,
! ROW=2 takes the ELSEWHERE path that carries the cross-file call.
      PROGRAM GAP_MAIN
      CALL GAP_WE ( 1 )
      CALL GAP_WE ( 2 )
      END PROGRAM GAP_MAIN
