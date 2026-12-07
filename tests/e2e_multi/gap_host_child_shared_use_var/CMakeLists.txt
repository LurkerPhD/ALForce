# gap_host_child_shared_use_var — a CONTAINS internal subroutine whose OWN
# `USE ... ONLY:` imports module variables (err/f06) that the HOST also
# imports from the SAME module.  The internal subroutine lowers to a lambda;
# the child-side alias `auto x = F2C_ABI_MODULE(mod, x);` (bound by fix
# 89523661) is then rewritten by the HOST's recursive alias walk to
# `auto x = x;` → 'use of x before deduction of auto' → BUILD_FAIL, mirroring
# BAR1.cpp:125-126 in the SHELL_ABD_MATRICES re-verify cycle (045.log).
#
# sub.f90 is converted to C++; mod.f90 and driver.f90 stay native Fortran.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_host_child_shared_use_var")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_host_child_shared_use_var_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_host_child_shared_use_var_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_host_child_shared_use_var_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
alforce_add_convert(gap_host_child_shared_use_var sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_host_child_shared_use_var_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_host_child_shared_use_var_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_host_child_shared_use_var_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_host_child_shared_use_var_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_host_child_shared_use_var_cpp f2c_gap_host_child_shared_use_var_convert)
add_dependencies(all_cpp f2c_gap_host_child_shared_use_var_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_host_child_shared_use_var"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_host_child_shared_use_var" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_host_child_shared_use_var" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
