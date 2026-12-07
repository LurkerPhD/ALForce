# gap_head_array — COMMON array HEAD shadowed by subroutine HEAD in
# another file.  Extracted from benchmarks/NASTRAN-95/source/mis/adrprt.f.
#
# Fortran reference: both files compiled together
# C++ conversion:   only gap_head_array.f is converted (subroutine HEAD
#                    remains Fortran to test mixed-call ABI)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS gap_head_array.f gap_head_array_sub.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_head_array")
add_executable(f2c_gap_head_array_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_head_array_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline) ─────────────────────────────
alforce_add_convert(gap_head_array gap_head_array.f)

# ── 3) C++ executable (gap_head_array.f converted, sub stays Fortran) ──
# Use explicit compile+link steps to avoid ifort's for_main.o conflict
# when C++ provides main().
set(GENERATED_CPP "${GEN_DIR}/gap_head_array.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Check for COMMON blocks → common_blocks.cpp
set(HAS_COMMON FALSE)
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/gap_head_array.f" COMMON_LINES REGEX "^[^cC*!].*[Cc][Oo][Mm][Mm][Oo][Nn][ \t]+/")
if(COMMON_LINES)
    set(HAS_COMMON TRUE)
endif()
set(ALL_CPP_SRCS "${GENERATED_CPP}")
if(HAS_COMMON)
    list(APPEND ALL_CPP_SRCS "${GEN_DIR}/common_blocks.cpp")
endif()
set_source_files_properties(${ALL_CPP_SRCS} PROPERTIES GENERATED TRUE)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

set(MIXED_WD "${GEN_DIR}/mixed")

# Compile native Fortran files to object files
string(REPLACE " " ";" FORT_FLAGS "${CMAKE_Fortran_FLAGS}")
set(FORT_OBJS "")
list(APPEND FORT_OBJS "${MIXED_WD}/gap_head_array_sub.f.o")
add_custom_command(OUTPUT "${MIXED_WD}/gap_head_array_sub.f.o"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${MIXED_WD}"
    COMMAND "${CMAKE_Fortran_COMPILER}" ${FORT_FLAGS}
        -c "${CMAKE_CURRENT_SOURCE_DIR}/gap_head_array_sub.f"
        -o "${MIXED_WD}/gap_head_array_sub.f.o"
    COMMENT "Fortran compile: gap_head_array_sub.f")

# Compile generated C++ files to object files
set(CPP_OBJS "")
foreach(S ${ALL_CPP_SRCS})
    get_filename_component(S_BASE "${S}" NAME_WE)
    set(CPP_OBJ "${MIXED_WD}/${S_BASE}.cpp.o")
    add_custom_command(OUTPUT "${CPP_OBJ}"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${MIXED_WD}"
        COMMAND "${CMAKE_CXX_COMPILER}" -std=c++17 -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            -c "${S}" -o "${CPP_OBJ}"
        DEPENDS "${S}"
        COMMENT "C++ compile: ${S_BASE}.cpp")
    list(APPEND CPP_OBJS "${CPP_OBJ}")
endforeach()

# Link all objects — C++ provides main(), so use -nofor-main to skip ifort's MAIN__.
set(ALL_OBJS ${FORT_OBJS} ${CPP_OBJS})
if(FC_COMPILER MATCHES "ifort")
    add_custom_command(OUTPUT "${GEN_DIR}/f2c_gap_head_array_cpp"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
        COMMAND "${CMAKE_Fortran_COMPILER}" -nofor-main ${ALL_OBJS}
            -o "${GEN_DIR}/f2c_gap_head_array_cpp"
            -lm -lstdc++
        DEPENDS ${ALL_OBJS}
        COMMENT "[link] gap_head_array (ifort)")
else()
    add_custom_command(OUTPUT "${GEN_DIR}/f2c_gap_head_array_cpp"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
        COMMAND "${CMAKE_CXX_COMPILER}" ${ALL_OBJS}
            -o "${GEN_DIR}/f2c_gap_head_array_cpp"
            -lm -lgfortran
        DEPENDS ${ALL_OBJS}
        COMMENT "[link] gap_head_array (gfortran)")
endif()

add_custom_target(f2c_gap_head_array_cpp ALL
    DEPENDS f2c_gap_head_array_convert "${GEN_DIR}/f2c_gap_head_array_cpp")

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_head_array_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_head_array_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_head_array"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_head_array" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_head_array" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
