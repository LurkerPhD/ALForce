# gap_select_case_call_missing_include — cross-file CALL inside a SELECT
# CASE branch loses its #include in generated C++.
#
# Extracted from MYSTRAN EMG4/MITC4_COVARIANT_STRAIN_DIRECT_INTERPOLATION.f90
# (BUILD_FAIL: 'outa_here_' was not declared in this scope).
#
# Sources:
#   driver.f90            PROGRAM — native Fortran entry, calls GAP_CALL
#                         on both paths (ROW=1 normal, ROW=2 error path)
#   gap_outa_interface.f90 MODULE GAP_OUTA_Interface — INTERFACE block
#                         declaring SUBROUTINE GAP_OUTA (mirrors MYSTRAN
#                         Interfaces/OUTA_HERE_Interface.f90)
#   gap_outa.f90          SUBROUTINE GAP_OUTA — the callee definition,
#                         converted to C++ (mirrors UTIL/OUTA_HERE.f90)
#   gap_call.f90          SUBROUTINE GAP_CALL — USEs the interface module
#                         and CALLs GAP_OUTA from the CASE DEFAULT branch,
#                         converted to C++ (mirrors the failing stem)
#
# Gap: CrossFilePass never scans SELECT CASE branch bodies for cross-file
# call targets, so gap_call.cpp invokes F2C_ABI_PROC(gap_outa)(...) without
# #include "gap_outa.h" → 'gap_outa_' was not declared in this scope.
#
# Targets:
#   f2c_gap_select_case_call_missing_include_<fc> — all-Fortran reference
#   f2c_gap_select_case_call_missing_include_cpp  — driver.f90 native
#        Fortran; gap_call.f90 + gap_outa.f90 -> C++

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 gap_outa_interface.f90 gap_outa.f90 gap_call.f90)

# ── Read f2c_convert.txt ──────────────────────────────────────
set(CONVERT_LIST "${CMAKE_CURRENT_SOURCE_DIR}/f2c_convert.txt")
set(CONVERT_FILES "")
if(EXISTS "${CONVERT_LIST}")
    file(STRINGS "${CONVERT_LIST}" CONVERT_FILES REGEX "^[^#].+")
endif()

set(CPP_SRCS "")
set(NATIVE_SRCS "")
foreach(S ${FORT_SRCS})
    get_filename_component(S_NAME "${S}" NAME)
    list(FIND CONVERT_FILES "${S_NAME}" _idx)
    if(_idx GREATER -1)
        list(APPEND CPP_SRCS "${S}")
    else()
        list(APPEND NATIVE_SRCS "${S}")
    endif()
endforeach()

message(STATUS "  gap_select_case_call_missing_include: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_select_case_call_missing_include")
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran executable ────────────────────────────────────
add_executable(f2c_gap_select_case_call_missing_include_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_select_case_call_missing_include_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target ────────────────────────────────────────
alforce_add_convert(gap_select_case_call_missing_include
    driver.f90 gap_outa_interface.f90 gap_outa.f90 gap_call.f90)

# ── 3) C++ executable (driver.f90 Fortran, gap_call.cpp+gap_outa.cpp C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/gap_call.cpp"
    "${GEN_DIR}/gap_outa.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Check for COMMON blocks
set(HAS_COMMON FALSE)
foreach(S ${CPP_SRCS})
    file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/${S}" COMMON_LINES REGEX
     "^[^cC*!].*[Cc][Oo][Mm][Mm][Oo][Nn][ \t]+/")
    if(COMMON_LINES)
        set(HAS_COMMON TRUE)
    endif()
endforeach()
if(HAS_COMMON)
    list(APPEND GENERATED_CPP "${GEN_DIR}/common_blocks.cpp")
endif()

add_executable(f2c_gap_select_case_call_missing_include_cpp
    driver.f90 gap_outa_interface.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_select_case_call_missing_include_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
    # Both this target and the Fortran reference target compile
    # gap_outa_interface.f90 (a MODULE).  With a shared default module dir,
    # two rules generate the same gap_outa_interface.mod and ninja aborts
    # the whole build ("multiple rules generate") — which cascades into
    # CPP_BUILD_FAIL for every subsequent test in a full regression.
    # A dedicated module dir per target resolves the collision.
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
)
target_include_directories(f2c_gap_select_case_call_missing_include_cpp PRIVATE
    "${GEN_DIR}" "${GEN_DIR}/mod_cpp" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_select_case_call_missing_include_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_select_case_call_missing_include_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_select_case_call_missing_include_cpp)

# ── 4) CTest — compare ───────────────────────────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_select_case_call_missing_include"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_select_case_call_missing_include" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_select_case_call_missing_include" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
