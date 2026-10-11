! Native Fortran entry point.  It calls an EXTERNAL procedure (not a module),
! so it needs no .mod from the converted side — the mixed build links
! vsub.cpp's symbol.  (The base case's driver `use`s a converted module and
! therefore needs that module's .mod; see this variant's CMakeLists.txt.)
program vdriver
  implicit none
  call vsub()
end program vdriver
