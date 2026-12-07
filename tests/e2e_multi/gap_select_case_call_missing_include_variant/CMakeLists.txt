# gap_select_case_call_missing_include_variant — discriminating variant:
# cross-file CALL inside a NAMED CASE branch (not CASE DEFAULT).  A fix
# that only scans HirSelectCase.default_body, or one that special-cases
# the DEFAULT branch, would still fail here.
#
# Sources:
#   driver.f90              PROGRAM — native Fortran entry, ROW=2 drives
#                           the named CASE (2) branch
#   gap_variant_callee.f90  SUBROUTINE GAP_VARIANT_CALLEE — callee
#                           definition, converted to C++
#   gap_variant_call.f90    SUBROUTINE GAP_VARIANT_CALL — SELECT CASE
#                           with the cross-file CALL in CASE (2),
#                           converted to C++
#
# Targets:
#   f2c_gap_select_case_call_missing_include_variant_<fc> — all-Fortran ref
#   f2c_gap_select_case_call_missing_include_variant_cpp  — driver.f90
#        native Fortran; gap_variant_call.f90 + gap_variant_callee.f90 -> C++

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 gap_variant_callee.f90 gap_variant_call.f90)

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

message(STATUS "  gap_select_case_call_missing_include_variant: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_select_case_call_missing_include_variant")
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran executable ────────────────────────────────────
add_executable(f2c_gap_select_case_call_missing_include_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_select_case_call_missing_include_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target ────────────────────────────────────────
alforce_add_convert(gap_select_case_call_missing_include_variant
    driver.f90 gap_variant_callee.f90 gap_variant_call.f90)

# ── 3) C++ executable (driver.f90 Fortran, gap_variant_call.cpp+
#    gap_variant_callee.cpp C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/gap_variant_call.cpp"
    "${GEN_DIR}/gap_variant_callee.cpp")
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

add_executable(f2c_gap_select_case_call_missing_include_variant_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_select_case_call_missing_include_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_select_case_call_missing_include_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_select_case_call_missing_include_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_select_case_call_missing_include_variant_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_select_case_call_missing_include_variant_cpp)

# ── 4) CTest — compare ───────────────────────────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_select_case_call_missing_include_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_select_case_call_missing_include_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_select_case_call_missing_include_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
