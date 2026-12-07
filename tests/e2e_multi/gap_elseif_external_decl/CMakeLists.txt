# gap_elseif_external_decl — ELSE IF branch CALL target gets no forward decl
# Source: benchmarks/MYSTRAN/Source/LK4/EIG_LANCZOS_ARPACK_ADAPTIVE.f90
# Prod cycle: EIG_LANCZOS_ARPACK_ADAPTIVE  Failure: BUILD_FAIL
# Root cause: collect_func_calls / _count_call_args do not traverse
# HirIf.else_if_blocks, so a CALL inside ELSE IF is invisible to
# ForwardDeclPass — no fallback extern declaration is emitted and the
# generated C++ fails to compile ('dgbtrf_' was not declared).
# main.f is converted; stubs.f stays Fortran (provides DPBTRF_/DGBTRF_
# symbols for the Fortran reference and would-be C++ exe).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f main.f stubs.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_elseif_external_decl")
add_executable(f2c_gap_elseif_external_decl_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_elseif_external_decl_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — only files listed in f2c_convert.txt) ─
alforce_add_convert(gap_elseif_external_decl driver.f main.f stubs.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f + stubs.f are Fortran, main.cpp is C++) ──
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_elseif_external_decl_cpp
    driver.f ${GENERATED_CPP} stubs.f)
set_target_properties(f2c_gap_elseif_external_decl_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_elseif_external_decl_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_elseif_external_decl_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_elseif_external_decl_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_elseif_external_decl_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_elseif_external_decl"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_elseif_external_decl" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_elseif_external_decl" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_elseif_external_decl;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
