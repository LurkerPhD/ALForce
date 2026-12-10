# gap_block_call_drops_cross_file_header — a call to a module procedure whose
# BODY lives in another file (a submodule) loses its header when the call sits
# inside a BLOCK construct.
#
# All four sources are converted to C++; the reference build is the same four
# sources compiled by the Fortran compiler.
#
# Baseline: FAIL — consumer.cpp refers to F2C_ABI_MODULE(gap_mod, twice_rk)
# but includes only gap_mod.h; the declaring header (gap_sub.h) is missing:
#   error: '__gap_mod_MOD_twice_rk' was not declared in this scope
#
# See the header comments in consumer.f90 / gap_sub.f90.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS gap_mod.f90 gap_sub.f90 consumer.f90 driver.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_block_call_drops_cross_file_header")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_block_call_drops_cross_file_header_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_block_call_drops_cross_file_header_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_block_call_drops_cross_file_header_${FC_COMPILER})

# ── 2) Convert target (pipeline — all four files → C++) ────────
alforce_add_convert(gap_block_call_drops_cross_file_header ${FORT_SRCS})

# ── 3) C++ executable (all four converted) ─────────────────────
set(GENERATED_CPP
    "${GEN_DIR}/gap_mod.cpp"
    "${GEN_DIR}/gap_sub.cpp"
    "${GEN_DIR}/consumer.cpp"
    "${GEN_DIR}/driver.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_block_call_drops_cross_file_header_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_block_call_drops_cross_file_header_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_block_call_drops_cross_file_header_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_block_call_drops_cross_file_header_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_block_call_drops_cross_file_header_cpp f2c_gap_block_call_drops_cross_file_header_convert)
add_dependencies(all_cpp f2c_gap_block_call_drops_cross_file_header_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_block_call_drops_cross_file_header"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_block_call_drops_cross_file_header" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_block_call_drops_cross_file_header" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
