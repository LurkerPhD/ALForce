# gap_elsewhere_call_abi — a call in an ELSEWHERE branch must be counted and
# ABI-classified like the same call in the WHERE body.
#
# Before the fix the ELSEWHERE call emitted no hidden CHARACTER length slot
# and contributed no slots to its callee's declared count, so the generated
# file had no declaration for IFUN to compile against — while the identical
# call in the WHERE body emitted both.
#
# main.f is converted; driver.f and stubs.f stay Fortran (stubs.f provides
# IFUN to both executables and, being outside the conversion, keeps the callee
# undefined so the fallback declaration is what gets tested).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f main.f stubs.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_elsewhere_call_abi")
add_executable(f2c_gap_elsewhere_call_abi_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_elsewhere_call_abi_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — only files listed in f2c_convert.txt) ─
alforce_add_convert(gap_elsewhere_call_abi driver.f main.f stubs.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f + stubs.f are Fortran, main.cpp is C++) ──
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_elsewhere_call_abi_cpp
    driver.f ${GENERATED_CPP} stubs.f)
set_target_properties(f2c_gap_elsewhere_call_abi_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_elsewhere_call_abi_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_elsewhere_call_abi_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_elsewhere_call_abi_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_elsewhere_call_abi_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_elsewhere_call_abi"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_elsewhere_call_abi" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_elsewhere_call_abi" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_elsewhere_call_abi;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
