# Test: gap_unf_cpp_rewind_stale_offset — sload_read.f converted to C++,
# main.f + prepare.f stay native Fortran.
#
# Reproduces MYSTRAN SLOAD_PROC failure (celas3_force_stress 904 EOF):
# the L1W scratch file is opened by native Fortran ('WRITE_STIME' writes
# an STIME record, BD_SLOAD appends (SETID,SPOINT,FMAG) data records,
# LINK1 reopens 'READ_STIME' and consumes the STIME record).  The
# converted C++ code then READs the data record, REWINDs, and READs the
# STIME record again.  The converted REWIND only rewinds the stdio
# stream; the tracked pread offset / Fortran runtime logical position
# stays at the previous read's end, so the second converted READ lands
# at EOF (IOSTAT=-1) instead of record 1.

set(FORT_SRCS main.f prepare.f sload_read.f)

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

message(STATUS "  gap_unf_cpp_rewind_stale_offset: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_unf_cpp_rewind_stale_offset")
get_filename_component(PROJ_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../.." ABSOLUTE)
set(CPP_EXE_DIR "${GEN_DIR}")

# ── 1) Fortran executable (reference) ──────────────────────────
add_executable(f2c_gap_unf_cpp_rewind_stale_offset_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_unf_cpp_rewind_stale_offset_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Mixed C++/Fortran executable ────────────────────────────
# sload_read.f → sload_read.cpp, main.f + prepare.f stay native Fortran.
# Compile each to .o, then link.
set(GENERATED_CPP "")
foreach(S ${CPP_SRCS})
    get_filename_component(S_BASE "${S}" NAME_WE)
    list(APPEND GENERATED_CPP "${GEN_DIR}/${S_BASE}.cpp")
endforeach()
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

set(MIXED_WD "${GEN_DIR}/mixed")

# Compile native Fortran files to object files
# CMAKE_Fortran_FLAGS is set at configure time by alforce_setup()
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

# Compile generated C++ files to object files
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

# Link all objects — Fortran linker provides Fortran I/O runtime.
set(ALL_OBJS ${FORT_OBJS} ${CPP_OBJS})
if(FC_COMPILER MATCHES "ifort")
    add_custom_command(OUTPUT "${CPP_EXE_DIR}/f2c_gap_unf_cpp_rewind_stale_offset_cpp"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
        COMMAND "${CMAKE_Fortran_COMPILER}" ${ALL_OBJS}
            -o "${CPP_EXE_DIR}/f2c_gap_unf_cpp_rewind_stale_offset_cpp"
            -lm -lstdc++
        DEPENDS ${ALL_OBJS}
        COMMENT "[link] gap_unf_cpp_rewind_stale_offset (ifort)")
else()
    add_custom_command(OUTPUT "${CPP_EXE_DIR}/f2c_gap_unf_cpp_rewind_stale_offset_cpp"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
        COMMAND "${CMAKE_CXX_COMPILER}" ${ALL_OBJS}
            -o "${CPP_EXE_DIR}/f2c_gap_unf_cpp_rewind_stale_offset_cpp"
            -lm -lgfortran
        DEPENDS ${ALL_OBJS}
        COMMENT "[link] gap_unf_cpp_rewind_stale_offset (gfortran)")
endif()

add_custom_target(f2c_gap_unf_cpp_rewind_stale_offset_cpp ALL
    DEPENDS "${CPP_EXE_DIR}/f2c_gap_unf_cpp_rewind_stale_offset_cpp")

add_dependencies(all_fortran  f2c_gap_unf_cpp_rewind_stale_offset_${FC_COMPILER})
add_dependencies(all_cpp      f2c_gap_unf_cpp_rewind_stale_offset_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../../cmake/alforce_test.cmake)
alforce_add_convert(gap_unf_cpp_rewind_stale_offset main.f prepare.f sload_read.f)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_unf_cpp_rewind_stale_offset"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_unf_cpp_rewind_stale_offset" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_unf_cpp_rewind_stale_offset" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
