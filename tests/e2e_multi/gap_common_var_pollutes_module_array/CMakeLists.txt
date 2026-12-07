# gap_common_var_pollutes_module_array — a COMMON-block INTEGER variable named
# ME (common.f90) shares its name with a module array REAL(DOUBLE),
# ALLOCATABLE :: ME(:,:) (mod.f90).  alforce's global symbol table merges the
# two, so the module array is lowered as a bare INTEGER scalar; the generated
# sub.cpp references `me` with no extern declaration → BUILD_FAIL.
#
# All three files are passed to the pipeline (internal), mirroring
# BANDIT_BLOCK_DATA.f90 / MODEL_STUF.f03 / EXPAND_MASS_DOFS.f90 all being
# passed to run_pipeline.py.  In the mixed build mod.f90 (the module defining
# ME) and common.f90 (the BLOCK DATA providing the COMMON storage) stay native
# Fortran, while sub.cpp is compiled from the converted subroutine.
#
# alforce:   FAIL (build: 'me' was not declared in this scope)
# Fortran:   PASS (prints PASS, 2.0, 4.0)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90 common.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_common_var_pollutes_module_array")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_common_var_pollutes_module_array_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_common_var_pollutes_module_array_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_common_var_pollutes_module_array_${FC_COMPILER})

# ── 2) Convert target (pipeline — common/mod/sub → C++) ──────────
#    All three files are passed to the pipeline so the COMMON ME and the
#    module ME are merged into one global symbol (the pollution trigger).
alforce_add_convert(gap_common_var_pollutes_module_array common.f90 mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 + common.f90 native, sub.cpp C++) ─
#    mod.f90 and common.f90 are compiled natively in the mixed build even
#    though they are in the convert list, mirroring the production mixed build
#    (MODEL_STUF stays .f03; BANDIT_BLOCK_DATA is converted but here we keep
#    the BLOCK DATA native to avoid a second conversion unit).
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_common_var_pollutes_module_array_cpp
    driver.f90 ${GENERATED_CPP} mod.f90 common.f90)
set_target_properties(f2c_gap_common_var_pollutes_module_array_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_common_var_pollutes_module_array_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_common_var_pollutes_module_array_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_common_var_pollutes_module_array_cpp f2c_gap_common_var_pollutes_module_array_convert)
add_dependencies(all_cpp f2c_gap_common_var_pollutes_module_array_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_common_var_pollutes_module_array"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_common_var_pollutes_module_array" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_common_var_pollutes_module_array" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
