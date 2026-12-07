# gap_internal_proc_use_module_var — an internal procedure (CONTAINS) that
# references a USE-imported module variable via host association loses the
# F2C_ABI_MODULE qualification in the generated lambda → BUILD_FAIL.
#
# sub_foo.f90 is converted to C++; mymod.f90 (the module defining `ndofl`) and
# driver.f90 stay native Fortran.  The host body emits
# `F2C_ABI_MODULE(mymod, ndofl) = ...` correctly, but the lambda lowering the
# internal subroutine `bar` emits a bare `ndofl = ndofl + 1;`, which g++
# rejects.
#
# alforce:   FAIL (build: 'ndofl' was not declared in this scope)
# Fortran:   PASS (prints ndofl= 16)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub_foo.f90 mymod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_internal_proc_use_module_var")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_internal_proc_use_module_var_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_internal_proc_use_module_var_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_internal_proc_use_module_var_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub_foo.f90 → C++) ──────
alforce_add_convert(gap_internal_proc_use_module_var sub_foo.f90)

# ── 3) C++ executable (driver.f90 + mymod.f90 native, sub_foo.cpp C++) ─
# mymod.f90 is compiled into both targets → each writes its own .mod, so the
# module directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/sub_foo.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_internal_proc_use_module_var_cpp
    driver.f90 ${GENERATED_CPP} mymod.f90)
set_target_properties(f2c_gap_internal_proc_use_module_var_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_internal_proc_use_module_var_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_internal_proc_use_module_var_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_internal_proc_use_module_var_cpp f2c_gap_internal_proc_use_module_var_convert)
add_dependencies(all_cpp f2c_gap_internal_proc_use_module_var_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_internal_proc_use_module_var"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_internal_proc_use_module_var" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_internal_proc_use_module_var" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
