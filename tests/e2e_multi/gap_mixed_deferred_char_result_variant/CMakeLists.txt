# gap_mixed_deferred_char_result_variant — discriminating variant for
# bidirectional deferred-length ALLOCATABLE CHARACTER function results,
# CHARACTER(LEN=*) dummy parameter ordering, polymorphic TBP dynamic
# dispatch, explicit INTERFACE externals, and procedure pointers.
#
# Fortran:   PASS (all 4 configs)
# alforce:   Must PASS (all 4 configs); defeats proxy fixes listed in README.md.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 consumer.f90 cpp_callee_mod.f90 native_mod.f90 native_ext.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_mixed_deferred_char_result_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_mixed_deferred_char_result_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_mixed_deferred_char_result_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_mixed_deferred_char_result_variant_${FC_COMPILER})

# ── 2) Convert target ──────────────────────────────────────────
alforce_add_convert(gap_mixed_deferred_char_result_variant ${FORT_SRCS})

# ── 3) C++ executable (driver + native_mod + native_ext native Fortran,
#      consumer.cpp + cpp_callee_mod.cpp C++) ──────────────────
set(GENERATED_CONSUMER "${GEN_DIR}/consumer.cpp")
set(GENERATED_CALLEE "${GEN_DIR}/cpp_callee_mod.cpp")
set_source_files_properties(${GENERATED_CONSUMER} ${GENERATED_CALLEE} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_mixed_deferred_char_result_variant_cpp
    driver.f90 ${GENERATED_CONSUMER} ${GENERATED_CALLEE} native_mod.f90 native_ext.f90)
set_target_properties(f2c_gap_mixed_deferred_char_result_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_mixed_deferred_char_result_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_compile_definitions(f2c_gap_mixed_deferred_char_result_variant_cpp PRIVATE ${F2C_BLAS_DEFS})
target_link_libraries(f2c_gap_mixed_deferred_char_result_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_mixed_deferred_char_result_variant_cpp f2c_gap_mixed_deferred_char_result_variant_convert)
add_dependencies(all_cpp f2c_gap_mixed_deferred_char_result_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_mixed_deferred_char_result_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_mixed_deferred_char_result_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_mixed_deferred_char_result_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
