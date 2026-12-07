# gap_entry_cross_file — ENTRY point cross-file reference broken
# Extracted from NASTRAN/mis/amgb1.f + algpr.f (BUG1 in if-debug)
#
# Gap: alforce does NOT emit #include "callee.h" in caller.h
#      because func_def_file only tracks main subroutine names,
#      not ENTRY point names.
#      Inline extern workaround is scoped inside {} → 2nd IF block fails.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f caller.f callee.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_entry_cross_file")
add_executable(f2c_gap_entry_cross_file_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_entry_cross_file_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (caller.f + callee.f for cross-file context) ─
alforce_add_convert(gap_entry_cross_file caller.f callee.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f Fortran entry, caller.cpp+callee.cpp C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/caller.cpp"
    "${GEN_DIR}/callee.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_entry_cross_file_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_entry_cross_file_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_entry_cross_file_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_entry_cross_file_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_entry_cross_file_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_entry_cross_file_cpp)

# ── 4) CTest ─────────────────────────────────────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_entry_cross_file"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_entry_cross_file" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_entry_cross_file" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_entry_cross_file;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
