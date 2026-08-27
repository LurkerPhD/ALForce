      MODULE M
      TYPE T
         INTEGER :: I = 0
         REAL(8), ALLOCATABLE :: A(:)
      END TYPE T
      TYPE(T), ALLOCATABLE :: P(:)
      END MODULE M
