# gap_cross_module_dtype_no_include — a subroutine USEs a derived type
# from another module (TYPE(OUTPUT_TARGETS) from TYPES_MOD) and takes it
# as a dummy argument.  The generated .h/.cpp for the subroutine reference
# struct output_targets but do not include the header generated from the
# defining module, so g++ fails: "'output_targets' was not declared in
# this scope" — same BUILD_FAIL as MYSTRAN stem COMPUTE_OUTPUT_TARGETS.
#
# Fortran:   PASS (prints PASS)
# alforce:   FAIL (BUILD_FAIL — missing DERIVED_DATA_TYPES.h equivalent)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS gap_ot_mod.f90 gap_ot_cnt_mod.f90 gap_ot_sub.f90 gap_ot_main.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_cross_module_dtype_no_include")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_cross_module_dtype_no_include_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_cross_module_dtype_no_include_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_cross_module_dtype_no_include_${FC_COMPILER})

# ── 2) Convert target (pipeline — all 4 files) ─────────────────
alforce_add_convert(gap_cross_module_dtype_no_include ${FORT_SRCS})

# ── 3) C++ executable (modules + main native, SET_TARGETS converted) ──
#    Only gap_ot_sub.f90 is linked as C++ — the mixed-build shape that
#    makes the missing TYPES_MOD header a hard compile error.
set(GENERATED_CPP "${GEN_DIR}/gap_ot_sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_cross_module_dtype_no_include_cpp
    ${GENERATED_CPP} gap_ot_mod.f90 gap_ot_cnt_mod.f90 gap_ot_main.f90)
set_target_properties(f2c_gap_cross_module_dtype_no_include_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_cross_module_dtype_no_include_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_cross_module_dtype_no_include_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_cross_module_dtype_no_include_cpp
    f2c_gap_cross_module_dtype_no_include_convert)
add_dependencies(all_cpp f2c_gap_cross_module_dtype_no_include_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_cross_module_dtype_no_include"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_cross_module_dtype_no_include" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_cross_module_dtype_no_include" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
