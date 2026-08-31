! gap_module_stub_line_truncation — a MODULE whose declaration line exceeds
! the 132-column free-form limit (long CHARACTER PARAMETER array constructor).
!
! deepf2c's step6 _generate_module_stub renders the declaration as a single
! Fortran line, so the generated <mod>_stub.f90 carries the same over-long
! line.  _compile_module_stubs then compiles the stub WITHOUT the
! -ffree-line-length-none flag the mixed build uses, so gfortran reports
! "Line truncated" and the stub fails to compile → <mod>.mod is never
! emitted → any still-Fortran consumer (`USE long_mod`) fails to build.
!
! Mirrors the MYSTRAN mixed-build break: Modules/OUTPUT4_MATRICES.f90 is
! PASS (C++) but its stub (CHARACTER PARAMETER arrays ALLOW_OU4_*_NAMES,
! lines > 132 cols) fails to compile, so Interfaces/LINK0_Interface.f90
! (still Fortran, `USE OUTPUT4_MATRICES`) fails with:
!
!   Fatal Error: Cannot open module file 'output4_matrices.mod'
!                for reading at (1): No such file or directory
!
! Fortran:   PASS (prints CCCC... then LLLL..., needs -ffree-line-length-none)
! deepf2c:   FAIL (BUILD_FAIL — gfortran compiling consumer.f90 cannot find
!                  long_mod.mod because the stub compile was truncated)
module long_mod
  implicit none
  integer, parameter :: N = 40
  character(16), parameter :: NAMES(N) = (/'AAAAAAAAAAAAAAAA', 'BBBBBBBBBBBBBBBB', 'CCCCCCCCCCCCCCCC', 'DDDDDDDDDDDDDDDD', 'EEEEEEEEEEEEEEEE', 'FFFFFFFFFFFFFFFF', 'GGGGGGGGGGGGGGGG', 'HHHHHHHHHHHHHHHH', 'IIIIIIIIIIIIIIII', 'JJJJJJJJJJJJJJJJ', 'KKKKKKKKKKKKKKKK', 'LLLLLLLLLLLLLLLL', 'MMMMMMMMMMMMMMM' // 'M', 'NNNNNNNNNNNNNNNN', 'OOOOOOOOOOOOOOOO', 'PPPPPPPPPPPPPPPP', 'QQQQQQQQQQQQQQQQ', 'RRRRRRRRRRRRRRRR', 'SSSSSSSSSSSSSSSS', 'TTTTTTTTTTTTTTTT', 'UUUUUUUUUUUUUUUU', 'VVVVVVVVVVVVVVVV', 'WWWWWWWWWWWWWWWW', 'XXXXXXXXXXXXXXXX', 'YYYYYYYYYYYYYYYY', 'ZZZZZZZZZZZZZZZZ', '0123456789ABCDEF', 'FEDCBA9876543210', 'AAAAAAAAAAAAAAAA', 'BBBBBBBBBBBBBBBB', 'CCCCCCCCCCCCCCCC', 'DDDDDDDDDDDDDDDD', 'EEEEEEEEEEEEEEEE', 'FFFFFFFFFFFFFFFF', 'GGGGGGGGGGGGGGGG', 'HHHHHHHHHHHHHHHH', 'IIIIIIIIIIIIIIII', 'JJJJJJJJJJJJJJJJ', 'KKKKKKKKKKKKKKKK', 'LLLLLLLLLLLLLLLL'/)
end module long_mod
