# gap_cross_file_var — cross-file variable/function name collision
# Extracted from benchmarks/NASTRAN-95/source/mis/alg11.f
#
# Gap: alforce skips declaration of local variables (SOLID, PLOAD)
# when their names match subroutines defined in another file,
# because _known_subroutines contains cross-file function names.
#
# Also reproduces GOTO-crosses-initialization when the skipped
# variable is assigned inline.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f main.f subs.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_cross_file_var")
add_executable(f2c_gap_cross_file_var_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_cross_file_var_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — main.f + subs.f for cross-file context) ─
alforce_add_convert(gap_cross_file_var main.f subs.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f is Fortran entry, main.cpp+subs.cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/main.cpp"
    "${GEN_DIR}/subs.cpp")
# Check for COMMON blocks → common_blocks.cpp
set(HAS_COMMON FALSE)
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/main.f" COMMON_LINES REGEX
 "^[^cC*!].*[Cc][Oo][Mm][Mm][Oo][Nn][ \t]+/")
if(COMMON_LINES)
    set(HAS_COMMON TRUE)
endif()
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/subs.f" COMMON_LINES_SUBS REGEX
 "^[^cC*!].*[Cc][Oo][Mm][Mm][Oo][Nn][ \t]+/")
if(COMMON_LINES_SUBS)
    set(HAS_COMMON TRUE)
endif()
if(HAS_COMMON)
    list(APPEND GENERATED_CPP "${GEN_DIR}/common_blocks.cpp")
endif()
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build
add_executable(f2c_gap_cross_file_var_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_cross_file_var_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_cross_file_var_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_cross_file_var_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_cross_file_var_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_cross_file_var_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_cross_file_var"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_cross_file_var" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_cross_file_var" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_cross_file_var;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
