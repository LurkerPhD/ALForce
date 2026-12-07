# gap_external_module_explicit_shape_arg — USE-imported EXPLICIT-SHAPE module
# array passed as a whole-array actual argument to an explicit-shape callee.
#
# MOD.f90 (defines `strain(9)`, an explicit-shape non-ALLOCATABLE array) and
# USE_STRN.f90 (using unit) are converted together — mirroring MODEL_STUF.f03
# and SOLID_STRAIN_OUTPUTS.f90 in the same full pipeline run.  PRIN_3D.f90
# (explicit-shape callee) and DRIVER.f90 (entry point) stay native Fortran.
#
# The generated USE_STRN.cpp references
# ``F2C_ABI_MODULE(gap_ext_expl_mod, strain).data()`` while USE_STRN.h declares
# ``extern f2c_r8 F2C_ABI_MODULE(gap_ext_expl_mod, strain)[9];`` — a bare C
# array has no .data() member → BUILD_FAIL, mirroring SOLID_STRAIN_OUTPUTS.cpp
# calling PRINCIPAL_3D(STRAIN, ...) with MODEL_STUF.f03 converted in the same
# run.
#
# alforce:   FAIL (build: request for member 'data' in non-class type
#                   'f2c_r8 [9]')
# Fortran:   PASS (prints 12.0 + GAP_SELFCHECK_PASS)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS DRIVER.f90 USE_STRN.f90 PRIN_3D.f90 MOD.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_external_module_explicit_shape_arg")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_external_module_explicit_shape_arg_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_external_module_explicit_shape_arg_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_external_module_explicit_shape_arg_${FC_COMPILER})

# ── 2) Convert target (pipeline — MOD.f90 + USE_STRN.f90 → C++) ─
# MOD.f90 (defining module) is in the convert list so the module variable
# STRAIN enters global_symbols as an array — exactly like MODEL_STUF.f03 being
# converted in the full MYSTRAN pipeline run.  The generated USE_STRN.h then
# declares the bare C array extern while USE_STRN.cpp calls .data() → BUILD_FAIL.
alforce_add_convert(gap_external_module_explicit_shape_arg MOD.f90 USE_STRN.f90)

# ── 3) C++ executable (all Fortran native, USE_STRN.cpp C++) ───
# MOD.f90 is compiled into both targets → each writes its own .mod, so the
# module directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/USE_STRN.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_external_module_explicit_shape_arg_cpp
    DRIVER.f90 PRIN_3D.f90 ${GENERATED_CPP} MOD.f90)
set_target_properties(f2c_gap_external_module_explicit_shape_arg_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_external_module_explicit_shape_arg_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_external_module_explicit_shape_arg_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_external_module_explicit_shape_arg_cpp f2c_gap_external_module_explicit_shape_arg_convert)
add_dependencies(all_cpp f2c_gap_external_module_explicit_shape_arg_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_external_module_explicit_shape_arg"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_external_module_explicit_shape_arg" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_external_module_explicit_shape_arg" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
