# gap_unf_fortran_open_scratch_variant - discriminating variant of
# gap_unf_fortran_open (SCRATCH connection).
# gap_unf_fortran_open proves the PERF + semantic path for a Fortran
# FILE_OPEN'd UNFORMATTED unit: UnitManager._record_adopted_unit() must
# carry the connection's REAL FORM= (queried from the Fortran runtime via
# INQUIRE) so f2c::write(u) auto-detection picks the buffered unformatted
# constructor and a converted INQUIRE(UNIT=, FORM=) answers "UNFORMATTED".
# That fix wired the REAL form through the NAMED-connection adoption
# paths (gfortran INQUIRE name path + ifort for_inquire path) but the
# NAMELESS fd-table-scan path (gfortran STATUS='SCRATCH' has no INQUIRE
# name yet IS a connected unformatted file) still defaulted UnitInfo.form
# to "FORMATTED", dropping the form already queried from the runtime.
#
# This variant discriminates the full-authority fix (fd-scan adoption
# must keep the form queried from the Fortran runtime) from any
# named-path-only patch: after the C++ side adopts a Fortran-opened
# SCRATCH UNFORMATTED unit and reads one record, a converted
# INQUIRE(UNIT=, FORM=) must answer "UNFORMATTED" — the same authority
# contract gap_unf_fortran_open_variant checks for FILE='unf_var.dat'.
# A patch that only wires the named paths leaves UnitInfo.form at
# "FORMATTED" for the SCRATCH unit, and the C++ INQUIRE answers
# "FORMATTED" → diff fails.
#
# Fortran: PASS (prints FORM=UNFORMATTED)
# alforce: FAIL before the fd-scan form fix (prints FORM=FORMATTED),
#          PASS after

set(FORT_SRCS main.f checker.f)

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

message(STATUS "  gap_unf_fortran_open_scratch_variant: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_unf_fortran_open_scratch_variant")
get_filename_component(PROJ_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../.." ABSOLUTE)
set(CPP_EXE_DIR "${GEN_DIR}")

# ── 1) Fortran executable (reference) ──────────────────────────
add_executable(f2c_gap_unf_fortran_open_scratch_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_unf_fortran_open_scratch_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Mixed C++/Fortran executable ────────────────────────────
set(GENERATED_CPP "")
foreach(S ${CPP_SRCS})
    get_filename_component(S_BASE "${S}" NAME_WE)
    list(APPEND GENERATED_CPP "${GEN_DIR}/${S_BASE}.cpp")
endforeach()
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

set(MIXED_WD "${GEN_DIR}/mixed")

string(REPLACE " " ";" FORT_FLAGS "${CMAKE_Fortran_FLAGS}")
set(FORT_OBJS "")
foreach(S ${NATIVE_SRCS})
    get_filename_component(S_BASE "${S}" NAME_WE)
    set(FORT_OBJ "${MIXED_WD}/${S_BASE}.f.o")
    add_custom_command(OUTPUT "${FORT_OBJ}"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${MIXED_WD}"
        COMMAND "${CMAKE_Fortran_COMPILER}" ${FORT_FLAGS}
            -c "${CMAKE_CURRENT_SOURCE_DIR}/${S}"
            -o "${FORT_OBJ}"
        DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/${S}"
        COMMENT "Fortran compile: ${S}")
    list(APPEND FORT_OBJS "${FORT_OBJ}")
endforeach()

set(CPP_OBJS "")
foreach(S ${GENERATED_CPP})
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

set(ALL_OBJS ${FORT_OBJS} ${CPP_OBJS})
if(FC_COMPILER MATCHES "ifort")
    add_custom_command(OUTPUT "${CPP_EXE_DIR}/f2c_gap_unf_fortran_open_scratch_variant_cpp"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
        COMMAND "${CMAKE_Fortran_COMPILER}" ${ALL_OBJS}
            -o "${CPP_EXE_DIR}/f2c_gap_unf_fortran_open_scratch_variant_cpp"
            -lm -lstdc++
        DEPENDS ${ALL_OBJS}
        COMMENT "[link] gap_unf_fortran_open_scratch_variant (ifort)")
else()
    add_custom_command(OUTPUT "${CPP_EXE_DIR}/f2c_gap_unf_fortran_open_scratch_variant_cpp"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
        COMMAND "${CMAKE_CXX_COMPILER}" ${ALL_OBJS}
            -o "${CPP_EXE_DIR}/f2c_gap_unf_fortran_open_scratch_variant_cpp"
            -lm -lgfortran
        DEPENDS ${ALL_OBJS}
        COMMENT "[link] gap_unf_fortran_open_scratch_variant (gfortran)")
endif()

add_custom_target(f2c_gap_unf_fortran_open_scratch_variant_cpp ALL
    DEPENDS "${CPP_EXE_DIR}/f2c_gap_unf_fortran_open_scratch_variant_cpp")

add_dependencies(all_fortran  f2c_gap_unf_fortran_open_scratch_variant_${FC_COMPILER})
add_dependencies(all_cpp      f2c_gap_unf_fortran_open_scratch_variant_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../../cmake/alforce_test.cmake)
alforce_add_convert(gap_unf_fortran_open_scratch_variant main.f checker.f)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_unf_fortran_open_scratch_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_unf_fortran_open_scratch_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_unf_fortran_open_scratch_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
