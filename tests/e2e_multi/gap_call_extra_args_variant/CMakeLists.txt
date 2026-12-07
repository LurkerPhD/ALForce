# gap_call_extra_args_variant — implicit-interface call with TWO surplus
# actuals (no CHARACTER): alforce must pad the callee signature to the
# global max ABI slots so the call compiles.
# Source: benchmarks/MYSTRAN/Source/LK9/L91/WRITE_ELEM_STRAINS.f90
# (same family as gap_call_extra_args).
# main.f + callee.f are converted; driver.f stays Fortran.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f main.f callee.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_call_extra_args_variant")
add_executable(f2c_gap_call_extra_args_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_call_extra_args_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (main.f + callee.f → C++) ─
alforce_add_convert(gap_call_extra_args_variant driver.f main.f callee.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f is Fortran; main.cpp + callee.cpp C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/main.cpp"
    "${GEN_DIR}/callee.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_call_extra_args_variant_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_call_extra_args_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_call_extra_args_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_call_extra_args_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_call_extra_args_variant_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_call_extra_args_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_call_extra_args_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_call_extra_args_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_call_extra_args_variant" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_call_extra_args_variant;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
