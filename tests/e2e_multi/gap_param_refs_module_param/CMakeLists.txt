# gap_param_refs_module_param — a USE-imported module variable whose Fortran
# name is a C++ keyword (TEMPLATE).  The alias binding declared
# `auto &template = F2C_ABI_MODULE(...)` — CppVarDecl emitted the raw name
# while the rewritten references rendered safe_name (template_), so the
# declaration did not compile (mirrors MYSTRAN DEALLOCATE_TEMPLATE:
# `expected unqualified-id before 'template'`).
#
# main.f90 is converted to C++; consts.f90 (defines TEMPLATE/NORMAL) stays
# native Fortran.
#
# alforce:   FAIL before fix (CPP_BUILD_FAIL), PASS after
# Fortran:   PASS

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f90 consts.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_param_refs_module_param")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_param_refs_module_param_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_param_refs_module_param_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_param_refs_module_param_${FC_COMPILER})

# ── 2) Convert target (pipeline — only main.f90 → C++) ──────────
alforce_add_convert(gap_param_refs_module_param main.f90)

# ── 3) C++ executable (consts.f90 native, main.cpp C++) ────────────
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_param_refs_module_param_cpp
    ${GENERATED_CPP} consts.f90)
set_target_properties(f2c_gap_param_refs_module_param_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_param_refs_module_param_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_param_refs_module_param_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_param_refs_module_param_cpp f2c_gap_param_refs_module_param_convert)
add_dependencies(all_cpp f2c_gap_param_refs_module_param_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_param_refs_module_param"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_param_refs_module_param" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_param_refs_module_param" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
