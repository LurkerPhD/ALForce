C     Two subroutines in one file may each have a LOCAL of the same name.
C
C     Fortran scoping makes that unambiguous: X in A and X in B are
C     different objects, and the program prints 1 2 then 3 4.  The
C     generated C++ must keep them apart too.
C
C     It does not, when the local is an EQUIVALENCE group carrying a DATA
C     initializer.  Such a local is hoisted to FILE scope so the aliases
C     can be laid over its storage, and the hoist names the storage after
C     the Fortran local -- so a second subroutine's same-named local is
C     emitted as a second definition of the same file-scope object:
C
C         static f2c::array<f2c_r8, 2> x(std::array<int, 2>{2, 2},
C                                         {1.E0, 2.E0, 0, 0});
C         static f2c::array<f2c_r8, 2> x(std::array<int, 2>{2, 2},
C                                         {3.E0, 4.E0, 0, 0});
C         error: redefinition of 'f2c::array<double, 2> x'
C
C     A plain DATA local (no EQUIVALENCE) does NOT trigger it: those stay
C     inside their function, where C++ scoping separates them for free.
C     A plain local without DATA does not either.  It takes the hoist --
C     EQUIVALENCE is what sends the storage to file scope.
C
C     Why it is not already covered: every fixture in the tree that
C     exercises EQUIVALENCE + DATA gives each subroutine its own names, or
C     puts each in its own file.  The collision needs BOTH -- two
C     subroutines, one file, the same local name, and an EQUIVALENCE
C     initialised by DATA.  This fixture is that shape and nothing else.
C
C     The file-scope storage has to be per-unit, the way a contained
C     local's static already is; naming it after the Fortran name plus a
C     unit discriminator would do it.  Whichever way it is fixed, the
C     value each subroutine prints must stay its own.
      PROGRAM EQLOCAL
      CALL A
      CALL B
      END

      SUBROUTINE A
      REAL*8 X(2,2), XA(2)
      EQUIVALENCE (X(1,1),XA(1))
      DATA XA/1.D0, 2.D0/
      WRITE(*,'(A,4F6.1)') 'A', X(1,1), X(2,1), X(1,2), X(2,2)
      END

      SUBROUTINE B
      REAL*8 X(2,2), XA(2)
      EQUIVALENCE (X(1,1),XA(1))
      DATA XA/3.D0, 4.D0/
      WRITE(*,'(A,4F6.1)') 'B', X(1,1), X(2,1), X(1,2), X(2,2)
      END
