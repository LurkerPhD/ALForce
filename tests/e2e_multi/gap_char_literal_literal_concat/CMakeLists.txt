# gap_char_literal_literal_concat — a USE-imported CHARACTER PARAMETER is
# inlined as a generic CppLiteral instead of the IR's canonical
# CppStringLiteral, so the `//` folder does not recognise it and two adjacent
# inlined constants are emitted as `const char [2] + const char [2]`
# (invalid C++).
#
# Extracted from 016-json-fortran (json_parameters.F90 start_array/end_array/
# single_quote, inlined into json_value_module.F90): the all-C++ build fails
# compiling json_value_module.cpp with 5 errors of the form
#   error: invalid operands of types 'const char [2]' and 'const char [2]'
#          to binary 'operator+'
#
# mod.f90 + sub.f90 are converted together (a USE-imported named constant is
# only inlined when its declaring module is part of the pipeline input).
# driver.f90 stays native Fortran, mirroring the production mixed build.
#
# Fortran: PASS (prints BUILT=['abc'], PAIR=ab!, NFAIL= 0, PASS)
# alforce: FAIL (BUILD_FAIL — 'const char [2]' + 'const char [2]')

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_char_literal_literal_concat")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_char_literal_literal_concat_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_char_literal_literal_concat_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_char_literal_literal_concat_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 + sub.f90 → C++) ─────
alforce_add_convert(gap_char_literal_literal_concat mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 native, mod.cpp + sub.cpp C++) ─
set(GENERATED_CPP
    "${GEN_DIR}/mod.cpp"
    "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_char_literal_literal_concat_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_char_literal_literal_concat_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_char_literal_literal_concat_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_char_literal_literal_concat_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_char_literal_literal_concat_cpp f2c_gap_char_literal_literal_concat_convert)
add_dependencies(all_cpp f2c_gap_char_literal_literal_concat_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_char_literal_literal_concat"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_char_literal_literal_concat" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_char_literal_literal_concat" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
