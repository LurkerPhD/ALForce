      program main
      Integer   DTYPES_datype(2)
      Integer, parameter:: DTYPES_typel = 1
      Integer, parameter:: DTYPES_typea = 4
      data DTYPES_datype  / &
                       DTYPES_typel,    & !   DTYPES_typel
                       DTYPES_typea /   !   DTYPES_typeec      

            print*, DTYPES_datype
        end