      program main
c     mimic cyct2b pattern: local EQUIVALENCE + DATA on REAL variable
      equivalence (zero, izero)
      data zero / 0.0 /
      izero = 42
      write(6, *) izero
      end
