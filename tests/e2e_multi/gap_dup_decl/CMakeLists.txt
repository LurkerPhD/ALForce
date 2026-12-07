# gap_dup_decl — COMMON variable duplicated in ENTRY function
# Extracted from benchmarks/NASTRAN-95/source/mis/basglb.f
#
# Gap: alforce generates conflicting declarations for variables
# that appear both as local INTEGER and COMMON block members,
# when multiple COMMON blocks and ENTRY points are present.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS gap_dup_decl.f gap_dup_decl_lib.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_dup_decl")
add_executable(f2c_gap_dup_decl_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_dup_decl_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline) ─────────────────────────────
alforce_add_convert(gap_dup_decl gap_dup_decl.f gap_dup_decl_lib.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (only the library file is converted) ───
set(GENERATED_CPP
    "${GEN_DIR}/gap_dup_decl_lib.cpp")
# Check for COMMON blocks → common_blocks.cpp
set(HAS_COMMON FALSE)
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/gap_dup_decl_lib.f" COMMON_LINES REGEX "^[^cC*!].*[Cc][Oo][Mm][Mm][Oo][Nn][ \t]+/")
if(COMMON_LINES)
    set(HAS_COMMON TRUE)
endif()
if(HAS_COMMON)
    list(APPEND GENERATED_CPP "${GEN_DIR}/common_blocks.cpp")
endif()
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran main program + C++ subroutine: use Fortran linker for for_main.o
add_executable(f2c_gap_dup_decl_cpp gap_dup_decl.f ${GENERATED_CPP})
set_target_properties(f2c_gap_dup_decl_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_dup_decl_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_dup_decl_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_dup_decl_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_dup_decl_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_dup_decl"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_dup_decl" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_dup_decl" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_dup_decl;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
