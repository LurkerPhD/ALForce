      PROGRAM SEQUENTIAL_CHOICES
      INTEGER V, W, U
#ifdef SWITCH_X
      V = 1
#else
      V = 2
#endif
#ifdef SWITCH_Y
      W = 3
#else
      W = 4
#endif
#if SWITCH_Z > 1
      U = 5
#else
      U = 6
#endif
      WRITE(*,'(3I4)') V, W, U
      END
