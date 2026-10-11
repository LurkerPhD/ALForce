! gap_module_type_component_missing_header — the derived type `ta` is defined in
! another module (a_mod) and used as a COMPONENT type of `tb` here.
!
! 溯源 (traceability):
!   benchmark/016-json-fortran/json-fortran/src/json_file_module.F90
!     use json_value_module      ! defines json_core / json_value
!     type :: json_file
!        type(json_core)              :: core
!        type(json_value),pointer     :: p
!     end type
!   Failure: BUILD_FAIL in the all-C++ sweep (build_jsonfortran):
!     curr/cpp_candidates/src/json_file_module.h:9:5: error: 'json_core' does not
!       name a type; did you mean 'json_file'?
!     curr/cpp_candidates/src/json_file_module.h:10:21: error: 'json_value' was
!       not declared in this scope
!     curr/cpp_candidates/src/json_file_module.h:10:31: error: template argument 1
!       is invalid
!
! 根因 (root cause, NOT fixed here): the emitted header for a module that
! USEs another module's derived type as a COMPONENT type defines
! `struct tb { ta inner; };` but never #includes the header that defines `ta`
! (a_mod.h).  The member's own #include graph is emitted only in the .cpp
! (`json_file_module.cpp` DOES include `src/json_value_module.h`), so any
! translation unit that reaches the struct through the .h — including the
! module's own .cpp, which includes its .h first — sees the bare name `ta`
! undeclared.  Every unit in the corpus is converted, so `ta` has no other
! declaration to fall back on.
!
! 判别轴 (discriminating axis): the type is referenced as a **struct component**
! of a type declared in the *consumer* module (definition site), not as a
! module variable's type (which lowers to a different `extern <type> ...`
! form).  A fix that only adds the include for module-variable externs leaves
! this shape broken.
module a_mod
  implicit none
  type :: ta
    integer :: k = 3
  end type ta
end module a_mod
