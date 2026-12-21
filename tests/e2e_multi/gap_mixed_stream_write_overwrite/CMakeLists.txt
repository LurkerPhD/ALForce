# Test: gap_mixed_stream_write_overwrite — driver.f90 converted to C++,
# native_reader.f90 stays native Fortran.
#
# Reproduces tblite regression after commit b66523390 (tblite/npy & tblite/npz):
# With F2C_MIXED_BUILD enabled (session converts PROGRAM while referencing a
# native external Fortran module), C++ opens a file with
# OPEN(NEWUNIT=io, FILE=..., FORM='unformatted', ACCESS='stream') and performs
# two consecutive WRITE(io) statements. The first WRITE writes the 8-byte
# header at offset 0; before the second WRITE, the runtime pulls the position
# from the second (Fortran runtime) connection which is still at 0, seeks back
# to offset 0, and overwrites the header with the payload bytes.

set(FORT_SRCS native_reader.f90 driver.f90)

# ── Read f2c_convert.txt ───────────────────────────────────────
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

message(STATUS "  gap_mixed_stream_write_overwrite: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_mixed_stream_write_overwrite")
get_filename_component(PROJ_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../.." ABSOLUTE)
set(CPP_EXE_DIR "${GEN_DIR}")

# ── 1) Fortran executable (reference) ──────────────────────────
add_executable(f2c_gap_mixed_stream_write_overwrite_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_mixed_stream_write_overwrite_${FC_COMPILER} PROPERTIES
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

# Compile native Fortran files to object files
string(REPLACE " " ";" FORT_FLAGS "${CMAKE_Fortran_FLAGS}")
set(FORT_OBJS "")
if(FC_COMPILER MATCHES "ifort")
    set(_MOD_FLAG "-module" "${MIXED_WD}")
else()
    set(_MOD_FLAG "-J${MIXED_WD}")
endif()
foreach(S ${NATIVE_SRCS})
    get_filename_component(S_BASE "${S}" NAME_WE)
    set(FORT_OBJ "${MIXED_WD}/${S_BASE}.f.o")
    add_custom_command(OUTPUT "${FORT_OBJ}"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${MIXED_WD}"
        COMMAND "${CMAKE_Fortran_COMPILER}" ${FORT_FLAGS}
            ${_MOD_FLAG}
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
    add_custom_command(OUTPUT "${CPP_EXE_DIR}/f2c_gap_mixed_stream_write_overwrite_cpp"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
        COMMAND "${CMAKE_Fortran_COMPILER}" ${ALL_OBJS}
            -o "${CPP_EXE_DIR}/f2c_gap_mixed_stream_write_overwrite_cpp"
            -lm -lstdc++
        DEPENDS ${ALL_OBJS}
        COMMENT "[link] gap_mixed_stream_write_overwrite (ifort)")
else()
    add_custom_command(OUTPUT "${CPP_EXE_DIR}/f2c_gap_mixed_stream_write_overwrite_cpp"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
        COMMAND "${CMAKE_CXX_COMPILER}" ${ALL_OBJS}
            -o "${CPP_EXE_DIR}/f2c_gap_mixed_stream_write_overwrite_cpp"
            -lm -lgfortran
        DEPENDS ${ALL_OBJS}
        COMMENT "[link] gap_mixed_stream_write_overwrite (gfortran)")
endif()

add_custom_target(f2c_gap_mixed_stream_write_overwrite_cpp ALL
    DEPENDS "${CPP_EXE_DIR}/f2c_gap_mixed_stream_write_overwrite_cpp")

add_dependencies(all_fortran  f2c_gap_mixed_stream_write_overwrite_${FC_COMPILER})
add_dependencies(all_cpp      f2c_gap_mixed_stream_write_overwrite_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../../cmake/alforce_test.cmake)
alforce_add_convert(gap_mixed_stream_write_overwrite native_reader.f90 driver.f90)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_mixed_stream_write_overwrite"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_mixed_stream_write_overwrite" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_mixed_stream_write_overwrite" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
