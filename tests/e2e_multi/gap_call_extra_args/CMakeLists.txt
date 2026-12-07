# gap_call_extra_args — implicit-interface call with more actuals than
# formals: alforce does not truncate the actual list, so the generated
# caller passes one extra pointer arg vs the callee's declared signature.
# Source: benchmarks/MYSTRAN/Source/LK9/L91/WRITE_ELEM_STRAINS.f90
# Prod cycle: WRITE_ELEM_STRAINS  Failure: BUILD_FAIL
# main.f + callee.f are converted; driver.f stays Fortran.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f main.f callee.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_call_extra_args")
add_executable(f2c_gap_call_extra_args_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_call_extra_args_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (main.f + callee.f → C++) ─
alforce_add_convert(gap_call_extra_args driver.f main.f callee.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f is Fortran; main.cpp + callee.cpp C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/main.cpp"
    "${GEN_DIR}/callee.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_call_extra_args_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_call_extra_args_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_call_extra_args_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_call_extra_args_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_call_extra_args_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_call_extra_args_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_call_extra_args"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_call_extra_args" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_call_extra_args" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_call_extra_args;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
