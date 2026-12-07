# gap_char2d_substr_assign — substring assignment to an element of a 2-D
# CHARACTER array imported from a module. LOADE.f90 does
#     OU4_PART_MAT_NAMES(I,1)(1:) = ' '
# alforce lowers it to `ou4_part_mat_names(i, 1).write_substr(...)`; the
# module header declares the array as a flat extern C array
#     extern f2c::fstring<16> F2C_ABI_MODULE(gap_char2d_mod, ou4_part_mat_names)[33 * 5]
# which has no operator(), so g++ fails with:
#     error: expression cannot be used as a function
#
# Minimal repro: mod.f90 (module with 2-D character arrays) + subs.f90
# (subroutine assigning an element substring). Cross-file conversion makes
# subs.cpp call `ou4_part_mat_names(i, 1)` on the flat extern array.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f subs.f90 mod.f90)

# ── 1) Fortran executable (reference) ─────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_char2d_substr_assign")
add_executable(f2c_gap_char2d_substr_assign_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_char2d_substr_assign_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)

# ── 2) Convert target (pipeline — both mod.f90 and subs.f90 so the
#       cross-file 2-D character array layout reproduces) ──────
alforce_add_convert(gap_char2d_substr_assign mod.f90 subs.f90)

# ── 3) C++ executable: Fortran driver + converted mod.cpp + subs.cpp.
#       subs.cpp calls ou4_part_mat_names(i, 1) on a flat extern C
#       array → compile error 'expression cannot be used as a function'. ──
set(GENERATED_CPP
    "${GEN_DIR}/mod.cpp"
    "${GEN_DIR}/subs.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build
add_executable(f2c_gap_char2d_substr_assign_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_char2d_substr_assign_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_char2d_substr_assign_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_char2d_substr_assign_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_char2d_substr_assign_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_char2d_substr_assign_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_char2d_substr_assign"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_char2d_substr_assign" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_char2d_substr_assign" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_char2d_substr_assign;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
