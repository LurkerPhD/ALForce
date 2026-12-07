# gap_elsewhere_call_missing_include — a cross-file function call appearing
# ONLY inside an ELSEWHERE branch loses its #include in the generated C++.
#
# The same call in the WHERE body includes the callee header and compiles; the
# ELSEWHERE branch does not, so the generated .cpp calls F2C_ABI_PROC(gap_wf)
# undeclared and the C++ executable fails to build:
#
#     error: 'gap_wf_' was not declared in this scope
#
# Both gap_we.f90 (the caller) and gap_wf.f90 (the callee) are converted, so
# the include is what makes the symbol visible (the round-21 ELSEWHERE gap was
# the ABI slot; this one is the cross-file include — same construct, same
# field, a different pass outside that repair surface).
#
# driver.f90 stays native Fortran and calls the converted caller, so the
# Fortran reference and the mixed C++ executable produce the same output.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 gap_wf.f90 gap_we.f90)

set(CONVERT_LIST "${CMAKE_CURRENT_SOURCE_DIR}/f2c_convert.txt")
set(CONVERT_FILES "")
if(EXISTS "${CONVERT_LIST}")
    file(STRINGS "${CONVERT_LIST}" CONVERT_FILES REGEX "^[^#].+")
endif()

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_elsewhere_call_missing_include")
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran executable ────────────────────────────────────
add_executable(f2c_gap_elsewhere_call_missing_include_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_elsewhere_call_missing_include_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target ────────────────────────────────────────
alforce_add_convert(gap_elsewhere_call_missing_include
    driver.f90 gap_wf.f90 gap_we.f90)

# ── 3) C++ executable (driver.f90 Fortran, gap_we.cpp + gap_wf.cpp C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/gap_we.cpp"
    "${GEN_DIR}/gap_wf.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_elsewhere_call_missing_include_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_elsewhere_call_missing_include_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_elsewhere_call_missing_include_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_elsewhere_call_missing_include_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_elsewhere_call_missing_include_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_elsewhere_call_missing_include_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_elsewhere_call_missing_include"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_elsewhere_call_missing_include" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_elsewhere_call_missing_include" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
