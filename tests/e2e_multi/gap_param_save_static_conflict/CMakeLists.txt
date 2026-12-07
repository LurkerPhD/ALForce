# gap_param_save_static_conflict — cross-file PARAMETER name collides with
# a -fno-automatic (SAVE) local variable
#
# Extracted from benchmarks/MYSTRAN/Source/LK9/L92/GP_FORCE_BALANCE_PROC.f90
# (BUILD_FAIL): the .h emitted `extern f2c_i4 ncols;` while the .cpp defined
# `static f2c_i4 ncols = {};` → "'ncols' was declared 'extern' and later
# 'static'".
#
# Mechanism:
#   * local_var.f90 declares a LOCAL variable NCOLS.  With --fno-automatic
#     the SAVE path hoists it to a file-scope `static` in local_var.cpp.
#   * param.f90 declares PARAMETER NCOLS = 2 in a DIFFERENT unit/file.
#     ParamCollectPass collects it into ctx.param_globals (project-wide),
#     and _build_param_globals decides this file "references" NCOLS (the
#     local variable use matches) and is not the defining file, so it emits
#     `extern f2c_i4 ncols;` into local_var.h.
#   * extern declaration (header) + static definition (.cpp) → C++ error.
#
# The same-name collision also happens when the PARAMETER and the local
# variable live in the same file (redefinition instead of extern+static).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 local_var.f90 param.f90)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_param_save_static_conflict")
add_executable(f2c_gap_param_save_static_conflict_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_param_save_static_conflict_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — both .f90 files so ctx.param_globals
#       collects NCOLS from param.f90 while local_var.f90 is lowered) ─
alforce_add_convert(gap_param_save_static_conflict ${FORT_SRCS})

# ── 3) C++ executable (driver.f90 is Fortran entry, both .cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/local_var.cpp"
    "${GEN_DIR}/param.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_param_save_static_conflict_cpp driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_param_save_static_conflict_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_param_save_static_conflict_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_param_save_static_conflict_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_param_save_static_conflict_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_param_save_static_conflict_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_param_save_static_conflict"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_param_save_static_conflict" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_param_save_static_conflict" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_param_save_static_conflict;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
