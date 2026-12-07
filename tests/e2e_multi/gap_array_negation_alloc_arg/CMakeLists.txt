# gap_array_negation_alloc_arg — negated whole ALLOCATABLE module array
# passed as an actual argument to a procedure call.
# Source: benchmarks/MYSTRAN/Source/LK4/EIG_GIV_MGIV.f90
# Prod cycle: LK4/EIG_GIV_MGIV  Failure: BUILD_FAIL
# Root cause: in multi-file mode, module-variable arrays are lowered to
# f2c::fortran_array<T,N> (gfortran descriptor) for ABI compatibility
# with the remaining Fortran files.  fortran_array has no unary
# operator-, so `CALL DSBGVX_GIV_MGIV(..., -BBAND, ...)` lowers to
# f2c_arg(-(F2C_ABI_MODULE(...))) -> C++ compile error.  Local and
# explicit-shape arrays lower to f2c::arr<T,N> which does have
# operator-, so single-file tests do not reproduce the failure.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS mod.f main.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_array_negation_alloc_arg")
add_executable(f2c_gap_array_negation_alloc_arg_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_array_negation_alloc_arg_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — both files) ────────────────
alforce_add_convert(gap_array_negation_alloc_arg mod.f main.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (mod.cpp + main.cpp) ───────────────────
set(GENERATED_CPP
    "${GEN_DIR}/mod.cpp"
    "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_array_negation_alloc_arg_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_array_negation_alloc_arg_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_array_negation_alloc_arg_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_array_negation_alloc_arg_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_array_negation_alloc_arg_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_array_negation_alloc_arg_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_array_negation_alloc_arg"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_array_negation_alloc_arg" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_array_negation_alloc_arg" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_array_negation_alloc_arg;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
