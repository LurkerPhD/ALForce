# gap_type_bound_call_on_reexported_type — USE'd module that DECLARES the type
# is not in the conversion set, the type is reached through a FACADE module
# that re-exports it, and it is used through a type-bound binding (H008 untyped
# HirMemberAccess).
# Source: benchmarks/016-json-fortran/json-fortran/test/jf_test_19.F90
#         + src/json_value_module.F90 (declares json_core)
#         + src/json_module.F90 (re-exports json_core via `use json_value_module`)
# Prod cycle: test/jf_test_19   Failure: F2C_FAIL
#
# alforce: FAIL — the convert target produces no trf_use.cpp
#   (error[H008]: unit 'TRF_USE' contains an untyped expression (HirMemberAccess)),
#   so the C++ executable has no such translation unit.
# gfortran: OK (driver + consumer + facade + declaring module, all native Fortran).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS trf_driver.f90 trf_use.f90 include/trf_facade.f90 include/trf_decl.f90)

# ── 1) Fortran executable (all four files native) ────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_type_bound_call_on_reexported_type")
add_executable(f2c_gap_type_bound_call_on_reexported_type_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_type_bound_call_on_reexported_type_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)

# ── 2) Convert target — f2c_convert.txt lists ONLY trf_use.f90 ──
# include/trf_decl.f90 and include/trf_facade.f90 are NOT passed to the helper
# (and not listed in f2c_convert.txt), so they are not pipeline inputs —
# exactly as in the corpus, where the whole src/ tree is on the include path
# but a producer is not in the conversion set until every consumer has PASSed
# (scripts_v2/edd/dependency.py::producer_ready).  The helper adds
# <dir>/include to the pipeline's --include-dir, so both modules stay
# *visible* (Fortran `use` resolution is by include path) while being absent
# from the conversion set.
alforce_add_convert(gap_type_bound_call_on_reexported_type trf_use.f90)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable: Fortran driver + Fortran modules + generated .cpp ──
# The two modules are compiled into BOTH targets, so each needs its own module
# directory or ninja reports "multiple rules generate .../trf_decl.mod".
# trf_facade must be compiled after trf_decl for the same reason a .mod chain
# always needs its producer first.
set(GENERATED_CPP "${GEN_DIR}/trf_use.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_type_bound_call_on_reexported_type_cpp
    trf_driver.f90 include/trf_facade.f90 include/trf_decl.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_type_bound_call_on_reexported_type_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_type_bound_call_on_reexported_type_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_type_bound_call_on_reexported_type_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_type_bound_call_on_reexported_type_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_type_bound_call_on_reexported_type_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_type_bound_call_on_reexported_type"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_type_bound_call_on_reexported_type" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_type_bound_call_on_reexported_type" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_type_bound_call_on_reexported_type;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
