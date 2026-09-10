C gap_blockdata_param_unit_scope.f - A BLOCK DATA unit's DATA initializer
C   must fold the named constant declared in ITS OWN program unit, not a
C   same-named PARAMETER of a sibling unit in the same file.
C
C Audit round-18 F-3.
C
C Fortran scopes a PARAMETER to its program unit (F2018 19.3.1): the
C   BLOCK DATA unit's DATA I /K/ folds its own K = 5, while S keeps its
C   own K = 99.  There is no cross-unit constant.
C
C deepf2c (before): the BLOCK DATA fold read the flat per-file PARAMETER
C   table, which is first-wins over the file's units - so the initializer
C   took whichever unit happened to be scanned first (S's 99).  Reordering
C   the program units in the file changed the emitted value.
C
C Fortran (gfortran): compiles and runs.
C Expected output:
C            5
C           99
      SUBROUTINE S
      PARAMETER (K = 99)
      WRITE(*,*) K
      END

      BLOCK DATA BD
      COMMON /BLKV/ I
      PARAMETER (K = 5)
      DATA I /K/
      END

      PROGRAM P
      COMMON /BLKV/ I
      WRITE(*,*) I
      CALL S
      END
