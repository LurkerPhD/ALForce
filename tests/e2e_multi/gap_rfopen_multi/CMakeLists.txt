# Test: gap_rfopen_multi — cross-file CHARACTER*(*) function call
# Source: benchmarks/NASTRAN-95/source/mds/rfopen.f
# Prod cycle: rfopen  Failure: BUILD_FAIL
#
# When caller.f (with external ENDPOS) and text77.f (defining
# INTEGER FUNCTION ENDPOS(STRING)) are in separate files, alforce
# generates a forward decl f2c_integer endpos_(void*) for caller.f's
# call, while text77.f's header has f2c_integer endpos_(void*, f2c_len)
# with the hidden CHARACTER length parameter.  The mismatch causes
# "conflicting declaration of C function" errors at function scope.
#
# Both files are converted to C++; driver.f stays native Fortran.

set(FORT_SRCS text77.f caller.f driver.f)

get_filename_component(PROJ_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../.." ABSOLUTE)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_rfopen_multi")

# ── Read f2c_convert.txt ───────────────────────────────────────
set(CONVERT_LIST "${CMAKE_CURRENT_SOURCE_DIR}/f2c_convert.txt")
set(CONVERT_FILES "")
if(EXISTS "${CONVERT_LIST}")
    file(STRINGS "${CONVERT_LIST}" CONVERT_FILES REGEX "^[^#].+")
endif()

# Separate: converted vs native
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

# ── 1) Fortran executable (reference) ──────────────────────────
add_executable(f2c_gap_rfopen_multi_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_rfopen_multi_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) C++ executable (mixed: C++ + native Fortran) ─────────
set(GENERATED_CPP "")
foreach(S ${CPP_SRCS})
    get_filename_component(S_BASE "${S}" NAME_WE)
    list(APPEND GENERATED_CPP "${GEN_DIR}/${S_BASE}.cpp")
endforeach()
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_rfopen_multi_cpp ${GENERATED_CPP} ${NATIVE_SRCS})
set_target_properties(f2c_gap_rfopen_multi_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_rfopen_multi_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_rfopen_multi_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_rfopen_multi_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_rfopen_multi_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../../cmake/alforce_test.cmake)
alforce_add_convert(gap_rfopen_multi caller.f text77.f driver.f)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_rfopen_multi"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_rfopen_multi" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_rfopen_multi" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
