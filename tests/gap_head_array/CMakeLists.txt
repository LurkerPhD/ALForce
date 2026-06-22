# gap_head_array — COMMON array HEAD shadowed by subroutine HEAD in
# another file.  Extracted from benchmarks/NASTRAN-95/source/mis/adrprt.f.
#
# Fortran reference: both files compiled together
# C++ conversion:   only gap_head_array.f is converted (subroutine HEAD
#                    remains Fortran to test mixed-call ABI)

include(../cmake/deepf2c_test.cmake)

set(FORT_SRCS gap_head_array.f gap_head_array_sub.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_head_array")
add_executable(f2c_gap_head_array_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_head_array_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline) ─────────────────────────────
deepf2c_add_convert(gap_head_array gap_head_array.f)

# ── 3) C++ executable (gap_head_array.f converted, sub stays Fortran) ──
set(GENERATED_CPP "${GEN_DIR}/gap_head_array.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

add_executable(f2c_gap_head_array_cpp ${GENERATED_CPP} gap_head_array_sub.f)
set_target_properties(f2c_gap_head_array_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_head_array_cpp PRIVATE
    "${GEN_DIR}" "${PROJ_ROOT}/src"
)
target_link_libraries(f2c_gap_head_array_cpp PRIVATE m stdc++)

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_head_array_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_head_array_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
add_test(NAME "gap_head_array"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/tests/cmake/f2c_diff.py"
        --name "gap_head_array" --fc "${FC_COMPILER}")
set_tests_properties("gap_head_array" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
