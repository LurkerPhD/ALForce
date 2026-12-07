# gap_char2d_substr_assign_variant — discriminating variant of
# gap_char2d_substr_assign: element substring read AND write on a 2-D
# CHARACTER module array with a 0-based lower bound
# (CHARACTER(16) :: OU4_PART_MAT_NAMES(0:32, 0:4)).  A proxy fix that
# flattens only the write path, or assumes 1-based lower bounds, fails
# here (read stays arr[(i)-1][(j)-1], or the 0-based offset is off by
# the lower bound).
#
# The authority fix reads the imported array's cpp_type (CppArrayType with
# lower_bounds [0, 0], extents [33, 5]) and renders flat column-major
# subscripts `ou4_part_mat_names[(col) * 33 + (row)]` on both paths.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f subs.f90 mod.f90)

# ── 1) Fortran executable (reference) ─────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_char2d_substr_assign_variant")
add_executable(f2c_gap_char2d_substr_assign_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_char2d_substr_assign_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)

# ── 2) Convert target (pipeline — both mod.f90 and subs.f90 so the
#       cross-file 2-D character array layout reproduces) ──────
alforce_add_convert(gap_char2d_substr_assign_variant mod.f90 subs.f90)

# ── 3) C++ executable: Fortran driver + converted mod.cpp + subs.cpp.
#       subs.cpp must subscript the flat extern C array with flattened
#       column-major indices on both the substring read and write. ──
set(GENERATED_CPP
    "${GEN_DIR}/mod.cpp"
    "${GEN_DIR}/subs.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build
add_executable(f2c_gap_char2d_substr_assign_variant_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_char2d_substr_assign_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_char2d_substr_assign_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_char2d_substr_assign_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_char2d_substr_assign_variant_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_char2d_substr_assign_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_char2d_substr_assign_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_char2d_substr_assign_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_char2d_substr_assign_variant" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_char2d_substr_assign_variant;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
