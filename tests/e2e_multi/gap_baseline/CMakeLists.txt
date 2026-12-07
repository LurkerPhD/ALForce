# gap_baseline — LSHIFT/RSHIFT statement functions in one unit (bufchk.f)
# globally pollute the symbol table, so calls in OTHER units (asdmap.f,
# autosv.f, autock.f) lower as bare `rshift(...)`/`lshift(...)` (no
# F2C_ABI_PROC wrap, args unwrapped) → 'rshift' was not declared in this
# scope (BUILD_FAIL).  mapfns_lib.f provides the ENTRY implementations so
# the Fortran side links and runs.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS gap_baseline.f bufchk_lib.f mapfns_lib.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_baseline")
add_executable(f2c_gap_baseline_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_baseline_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline) ─────────────────────────────
alforce_add_convert(gap_baseline ${FORT_SRCS})

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (all files converted) ────────────────
set(GENERATED_CPP
    "${GEN_DIR}/gap_baseline.cpp"
    "${GEN_DIR}/bufchk_lib.cpp"
    "${GEN_DIR}/mapfns_lib.cpp"
    "${GEN_DIR}/common_blocks.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_baseline_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_baseline_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE CXX
)
target_include_directories(f2c_gap_baseline_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_baseline_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_baseline_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_baseline_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_baseline"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_baseline" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_baseline" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
