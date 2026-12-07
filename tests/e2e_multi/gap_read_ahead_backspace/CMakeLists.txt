# gap_read_ahead_backspace — Fortran READ then C++ BACKSPACE on the same
# unit (the NEXTC0 pattern that broke MYSTRAN LINK0 bulk-data reading:
# ELEPRO "TOO MANY ELEMENTS. LIMIT = 3").
#
# Sources:
#   driver.f90   PROGRAM — builds a 3-card input, simulates the LOADB0
#                read loop: read parent card, record its id, call
#                NEXT_OR_BACK (continuation check), self-check ids
#   readline.f90 READ_LINE — native Fortran formatted read (stands in for
#                MYSTRAN's unconverted READ_BDF_LINE)
#   nextc_sim.f90 NEXT_OR_BACK — converted to C++; mirrors NEXTC0: reads
#                the next card via native READ_LINE, compares NEWTAG vs
#                OLDTAG, BACKSPACEs non-continuation lines
#
# Gap: f2c::backspace -> backspace_unit repositions the shared kernel file
# offset but never the gfortran runtime's LOGICAL record position (gfortran
# formatted READ has read-ahead), so the following native Fortran READ
# resumes AFTER the line that was rewound — the BACKSPACE is effectively a
# no-op for the Fortran reader and the card stream shifts.
#
# Targets:
#   f2c_gap_read_ahead_backspace_<fc> — all-Fortran reference
#   f2c_gap_read_ahead_backspace_cpp  — nextc_sim.f90 -> C++,
#        driver.f90 + readline.f90 stay native Fortran

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 readline.f90 nextc_sim.f90)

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

message(STATUS "  gap_read_ahead_backspace: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_read_ahead_backspace")
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran executable ────────────────────────────────────
add_executable(f2c_gap_read_ahead_backspace_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_read_ahead_backspace_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target ────────────────────────────────────────
alforce_add_convert(gap_read_ahead_backspace driver.f90 readline.f90 nextc_sim.f90)

# ── 3) C++ executable (driver.f90 + readline.f90 Fortran, nextc_sim.cpp C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/nextc_sim.cpp")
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

add_executable(f2c_gap_read_ahead_backspace_cpp
    driver.f90 readline.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_read_ahead_backspace_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_read_ahead_backspace_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_read_ahead_backspace_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_read_ahead_backspace_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_read_ahead_backspace_cpp)

# ── 4) CTest — compare ───────────────────────────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_read_ahead_backspace"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_read_ahead_backspace" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_read_ahead_backspace" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
