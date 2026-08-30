# gap_module_stub_missing_vars — a MODULE converted to C++ gets an EMPTY
# module stub compiled to a .mod (step6_transpile._compile_module_stubs),
# which shadows the real module for still-Fortran consumers.  A consumer
# that references module VARIABLES via `USE mod, ONLY: var` then fails:
#
#   gap_mod_def.f90   MODULE GAP_IOUNT1 (INTEGER :: ERR, F06) — converted to C++
#   main.f90          PROGRAM, USE GAP_IOUNT1, ONLY: ERR, F06   — stays Fortran
#
# The stub is `module GAP_IOUNT1 / implicit none / contains / end` — it has
# NO module-level variable declarations.  gfortran finds the stub .mod on
# the include path (GEN_DIR) before any real .mod and reports:
#
#   Error: Symbol 'err' referenced at (1) not found in module 'gap_iount1'
#
# Mirrors the MYSTRAN mixed-build break in bisect log 013.log: every
# Interfaces/*.f90 fails with `Symbol 'err' referenced at (1) not found in
# module 'iount1'` because cpp_candidates/<module>.mod (empty stub) shadows
# the real Modules/IOUNT1.f90 .mod for `USE IOUNT1, ONLY: ERR, F06`.
#
# Fortran:   PASS (prints gap_module_stub_missing_vars_ok)
# deepf2c:   FAIL (BUILD_FAIL — gfortran compiling main.f90 cannot find
#                  ERR/F06 in the stub .mod emitted for gap_mod_def.cpp)

include(../../cmake/deepf2c_test.cmake)

set(FORT_SRCS main.f90 gap_mod_def.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_stub_missing_vars")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_stub_missing_vars_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_stub_missing_vars_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_stub_missing_vars_${FC_COMPILER})

# ── 2) Convert target (pipeline — only gap_mod_def.f90 → C++) ─
deepf2c_add_convert(gap_module_stub_missing_vars ${FORT_SRCS})

# ── 3) C++ executable (main.f90 native, gap_mod_def.cpp C++) — main.f90
#        USEs GAP_IOUNT1, ONLY: ERR, F06; the .mod it resolves on the
#        include path (GEN_DIR) is the EMPTY stub compiled by the pipeline
#        → gfortran BUILD_FAIL ─
set(GENERATED_CPP "${GEN_DIR}/gap_mod_def.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_stub_missing_vars_cpp
    main.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_stub_missing_vars_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_stub_missing_vars_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src")
target_link_libraries(f2c_gap_module_stub_missing_vars_cpp PRIVATE m stdc++)
add_dependencies(f2c_gap_module_stub_missing_vars_cpp f2c_gap_module_stub_missing_vars_convert)
add_dependencies(all_cpp f2c_gap_module_stub_missing_vars_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_stub_missing_vars"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_stub_missing_vars" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_stub_missing_vars" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
