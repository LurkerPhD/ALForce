# gap_contains_ext_proc_call — CALL to external routine DSBTRD inside a
# CONTAINS internal subroutine (lowered to a C++ lambda) gets no forward decl.
#
# main.f is converted to C++; stubs.f (the DSBTRD definition) and driver.f
# stay native Fortran.  The generated main.cpp emits
# F2C_ABI_PROC(dsbtrd)(...) inside the lambda with no fallback extern
# declaration in main.h → BUILD_FAIL, mirroring EIG_LANCZOS_ARPACK.cpp:119.
#
# alforce:   FAIL (build: 'dsbtrd_' was not declared in this scope)
# Fortran:   PASS (prints GAP OK)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f main.f stubs.f)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_contains_ext_proc_call")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_contains_ext_proc_call_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_contains_ext_proc_call_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
add_dependencies(all_fortran f2c_gap_contains_ext_proc_call_${FC_COMPILER})

# ── 2) Convert target (pipeline — only main.f → C++) ──────────
alforce_add_convert(gap_contains_ext_proc_call main.f)

# ── 3) C++ executable (driver.f + stubs.f native, main.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_contains_ext_proc_call_cpp
    driver.f ${GENERATED_CPP} stubs.f)
set_target_properties(f2c_gap_contains_ext_proc_call_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_contains_ext_proc_call_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_contains_ext_proc_call_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_contains_ext_proc_call_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_contains_ext_proc_call_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_contains_ext_proc_call"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_contains_ext_proc_call" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_contains_ext_proc_call" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
