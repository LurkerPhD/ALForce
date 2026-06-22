# gap_dup_decl — COMMON variable duplicated in ENTRY function
# Extracted from benchmarks/NASTRAN-95/source/mis/basglb.f
#
# Gap: deepf2c generates conflicting declarations for variables
# that appear both as local INTEGER and COMMON block members,
# when multiple COMMON blocks and ENTRY points are present.

include(../cmake/deepf2c_test.cmake)

set(FORT_SRCS gap_dup_decl.f gap_dup_decl_lib.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_dup_decl")
add_executable(f2c_gap_dup_decl_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_dup_decl_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline) ─────────────────────────────
deepf2c_add_convert(gap_dup_decl gap_dup_decl.f gap_dup_decl_lib.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (only the library file is converted) ───
set(GENERATED_CPP
    "${GEN_DIR}/gap_dup_decl_lib.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_dup_decl_cpp gap_dup_decl.f ${GENERATED_CPP})
set_target_properties(f2c_gap_dup_decl_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE CXX
)
target_include_directories(f2c_gap_dup_decl_cpp PRIVATE
    "${GEN_DIR}" "${PROJ_ROOT}/src"
)
target_link_libraries(f2c_gap_dup_decl_cpp PRIVATE m stdc++)

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_dup_decl_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_dup_decl_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
add_test(NAME "gap_dup_decl"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/tests/cmake/f2c_diff.py"
        --name "gap_dup_decl" --fc "${FC_COMPILER}")
set_tests_properties("gap_dup_decl" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_dup_decl;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
