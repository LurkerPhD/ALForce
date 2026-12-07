# gap_alt_return_char_arg — alternate-return placeholder shifts call-site
# argument indexes; INTEGER literal actual misclassified as hidden CHAR len.
# Sources: benchmarks/NASTRAN-95/source/mis/a82int.f (ENTRY K82FP
#          (*,C,N,B,INT), C is CHARACTER*8)
#          benchmarks/NASTRAN-95/source/mis/ffread.f (CALL K82FP
#          (*3100,SAVE(KK),8,RC(KK),INT))
#
# Gap: HirCall.args excludes the alternate-return placeholder while the
# callee signature's params list includes it (HirParam is_alternate_return,
# first dummy).  CallABIClassifierPass and call_hir index callee params by
# call-site argument position, so every index is off by one: the INTEGER
# literal 8 (N's actual) is classified as the CHARACTER*8 dummy C's actual →
# lowered to a fake fstring<8>(8) temporary occupying N's slot, with the
# literal mis-emitted as the hidden length.  Runtime garbage N → the
# NASTRAN-95 D01-06-2A DIFF (N.GT.8/A82INT errors in the bulk-data echo).
#
# Targets:
#   f2c_gap_alt_return_char_arg_fortran — both files as Fortran
#   f2c_gap_alt_return_char_arg_cpp     — both files as C++ (full conversion)
include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f callee.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_alt_return_char_arg")
add_executable(f2c_gap_alt_return_char_arg_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_alt_return_char_arg_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — only files listed in f2c_convert.txt) ─
alforce_add_convert(gap_alt_return_char_arg main.f callee.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (both files converted) ────────────────
set(GENERATED_CPP
    "${GEN_DIR}/main.cpp"
    "${GEN_DIR}/callee.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Check for COMMON blocks
set(HAS_COMMON FALSE)
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/main.f" COMMON_LINES REGEX
 "^[^cC*!].*[Cc][Oo][Mm][Mm][Oo][Nn][ \t]+/")
if(COMMON_LINES)
    set(HAS_COMMON TRUE)
endif()
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/callee.f" COMMON_LINES_SUBS REGEX
 "^[^cC*!].*[Cc][Oo][Mm][Mm][Oo][Nn][ \t]+/")
if(COMMON_LINES_SUBS)
    set(HAS_COMMON TRUE)
endif()
if(HAS_COMMON)
    list(APPEND GENERATED_CPP "${GEN_DIR}/common_blocks.cpp")
endif()

add_executable(f2c_gap_alt_return_char_arg_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_alt_return_char_arg_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE CXX
)
target_include_directories(f2c_gap_alt_return_char_arg_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_alt_return_char_arg_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_alt_return_char_arg_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_alt_return_char_arg_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_alt_return_char_arg"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_alt_return_char_arg" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_alt_return_char_arg" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_alt_return_char_arg;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
