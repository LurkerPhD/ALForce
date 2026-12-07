# gap_char_param_global_ref — cross-file local CHARACTER PARAMETER merge
# Extracted from benchmarks/MYSTRAN/Source/LK4/EIG_LANCZOS_ARPACK_ADAPTIVE.f90
#
# Gap: alforce merges same-named local constants (CHARACTER, PARAMETER :: CR13)
# declared in multiple files into ONE global symbol. Only the alphabetically
# first file gets a definition; the others get only an extern reference.
# When the link set excludes the defining file (here: only bb_uses.cpp is
# linked; in production: bisect subset without GRID_PROC.cpp), the build fails
# with "undefined reference to `cr13'".

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f aa_defs.f bb_uses.f)

# ── 1) Fortran executable (all three files) ──────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_char_param_global_ref")
add_executable(f2c_gap_char_param_global_ref_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_char_param_global_ref_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — both files converted so the cross-file
#       PARAMETER merge triggers: definition lands in aa_defs.cpp) ──
alforce_add_convert(gap_char_param_global_ref aa_defs.f bb_uses.f)

# ── 3) C++ executable: link ONLY bb_uses.cpp (the referencing file).
#       aa_defs.cpp (the defining file) is intentionally left out — this
#       reproduces the production bisect subset where GRID_PROC.cpp (the
#       file that happened to define cr13) was not part of the link set. ──
set(GENERATED_CPP
    "${GEN_DIR}/bb_uses.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build
add_executable(f2c_gap_char_param_global_ref_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_char_param_global_ref_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_char_param_global_ref_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_char_param_global_ref_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_char_param_global_ref_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_char_param_global_ref_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_char_param_global_ref"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_char_param_global_ref" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_char_param_global_ref" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_char_param_global_ref;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
