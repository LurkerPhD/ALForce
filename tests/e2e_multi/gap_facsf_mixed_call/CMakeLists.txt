# gap_facsf_mixed_call — mixed CHARACTER/INTEGER array actuals to INTEGER
#                        ENTRY dummy
# Sources: benchmarks/NASTRAN-95/source/mds/dummy.f (ENTRY FACSF)
#          benchmarks/NASTRAN-95/source/mds/ff.f (I = FACSF(USE), CHAR arr)
#          benchmarks/NASTRAN-95/source/mis/ffread.f (I = FACSF(UNIVC), INT arr)
#
# Gap: the CHARACTER array actual gains a hidden length slot, so
# max_call_arg_counts pads facsf_'s definition to (void*, f2c_len).  The
# INTEGER array call site emits a single data-pointer argument; it only
# compiles when the padded hidden length slot's default (= -1) appears in
# the .h forward declaration (fix-pending → CPP_BUILD_FAIL
# "too few arguments"; fixed → PASS).
#
# Targets:
#   f2c_gap_facsf_mixed_call_fortran  — all files as Fortran
#   f2c_gap_facsf_mixed_call_cpp      — all files → C++ (pure C++)

# ── Source files ──────────────────────────────────────────────
set(FORT_SRCS dummy.f main.f)

# ── Read f2c_convert.txt: which files get converted to C++ ───
set(CONVERT_LIST "${CMAKE_CURRENT_SOURCE_DIR}/f2c_convert.txt")
set(CONVERT_FILES "")
if(EXISTS "${CONVERT_LIST}")
    file(STRINGS "${CONVERT_LIST}" CONVERT_FILES REGEX "^[^#].+")
endif()

# Separate: converted files (→ C++) vs native Fortran files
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

message(STATUS "  gap_facsf_mixed_call: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_facsf_mixed_call")

# Project root  (test/gap_facsf_mixed_call → test → f2c)
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran executable (all files as Fortran) ─────────────
add_executable(f2c_gap_facsf_mixed_call_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_facsf_mixed_call_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) C++ executable (all → C++) ────────────────────────────
set(GENERATED_CPP "")
foreach(S ${CPP_SRCS})
    get_filename_component(S_BASE "${S}" NAME_WE)
    list(APPEND GENERATED_CPP "${GEN_DIR}/${S_BASE}.cpp")
endforeach()

set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_facsf_mixed_call_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_facsf_mixed_call_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)
target_include_directories(f2c_gap_facsf_mixed_call_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_facsf_mixed_call_cpp PRIVATE m ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran  f2c_gap_facsf_mixed_call_${FC_COMPILER})
add_dependencies(all_cpp      f2c_gap_facsf_mixed_call_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../../cmake/alforce_test.cmake)
alforce_add_convert(gap_facsf_mixed_call dummy.f main.f)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_facsf_mixed_call"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_facsf_mixed_call" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_facsf_mixed_call" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
