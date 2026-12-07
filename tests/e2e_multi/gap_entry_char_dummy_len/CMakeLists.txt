# gap_entry_char_dummy_len — ENTRY with CHARACTER dummy: hidden length arg
# Sources: benchmarks/NASTRAN-95/source/mis/a42a8.f (ENTRY A42K8, dummy KC
#          is CHARACTER*8)
#          benchmarks/NASTRAN-95/source/mis/bug.f (CALL A42K8)
#
# Gap: alforce resolves the ENTRY's params (HirEntry.params) to cpp_type
# None — param_resolution only walks hu.params / hu.contains, never
# hu.entries.  The generated a42a8.h reserves the hidden CHARACTER length
# slot (void a42k8_(void*, void*, void*, f2c_len)) but bug.cpp calls with
# 3 args → "too few arguments to function" BUILD_FAIL (NASTRAN-95 bug.o).
#
# Targets:
#   f2c_gap_entry_char_dummy_len_fortran  — all files as Fortran
#   f2c_gap_entry_char_dummy_len_cpp      — bug.f + a42a8.f → C++, driver.f stays Fortran

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f bug.f a42a8.f)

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

message(STATUS "  gap_entry_char_dummy_len: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_entry_char_dummy_len")
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran executable ────────────────────────────────────
add_executable(f2c_gap_entry_char_dummy_len_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_entry_char_dummy_len_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target ────────────────────────────────────────
alforce_add_convert(gap_entry_char_dummy_len bug.f a42a8.f)

# ── 3) C++ executable (driver.f is Fortran, bug.cpp+a42a8.cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/bug.cpp"
    "${GEN_DIR}/a42a8.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Check for COMMON blocks
set(HAS_COMMON FALSE)
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/bug.f" COMMON_LINES REGEX
 "^[^cC*!].*[Cc][Oo][Mm][Mm][Oo][Nn][ \t]+/")
if(COMMON_LINES)
    set(HAS_COMMON TRUE)
endif()
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/a42a8.f" COMMON_LINES_SUBS REGEX
 "^[^cC*!].*[Cc][Oo][Mm][Mm][Oo][Nn][ \t]+/")
if(COMMON_LINES_SUBS)
    set(HAS_COMMON TRUE)
endif()
if(HAS_COMMON)
    list(APPEND GENERATED_CPP "${GEN_DIR}/common_blocks.cpp")
endif()

add_executable(f2c_gap_entry_char_dummy_len_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_entry_char_dummy_len_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_entry_char_dummy_len_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_entry_char_dummy_len_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_entry_char_dummy_len_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_entry_char_dummy_len_cpp)

# ── 4) CTest — compare ───────────────────────────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_entry_char_dummy_len"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_entry_char_dummy_len" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_entry_char_dummy_len" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
