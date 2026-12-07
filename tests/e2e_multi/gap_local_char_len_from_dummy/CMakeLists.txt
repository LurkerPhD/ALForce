# gap_local_char_len_from_dummy — main_sub.f converted to C++, driver.f and
# shift_sub.f stay Fortran.  A local CHARACTER var declared with the length
# of a LEN(*) dummy (CHARACTER(LEN=LEN(CARD))) is lowered to fstring<1>;
# the hidden length passed to the native-Fortran callee is 1 instead of
# LEN(CARD), tripping gfortran's -fcheck=all string-length check at run time
# (mirrors CC_TITL.f90 → CRASHED on MYSTRAN 103_one_subcase.bdf).

set(FORT_SRCS driver.f main_sub.f shift_sub.f)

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

message(STATUS "  gap_local_char_len_from_dummy: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_local_char_len_from_dummy")
get_filename_component(PROJ_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../.." ABSOLUTE)
set(CPP_EXE_DIR "${GEN_DIR}")

# MYSTRAN builds its Fortran sources with -fcheck=all; without it gfortran
# does not emit the string-length check that turns this gap into a CRASHED.
if(FC_COMPILER MATCHES "gfortran")
    set(F2C_FORT_CHECK "-fcheck=all")
else()
    set(F2C_FORT_CHECK "")
endif()

# ── 1) Fortran executable (reference) ──────────────────────────
add_executable(f2c_gap_local_char_len_from_dummy_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_local_char_len_from_dummy_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_FLAGS "${F2C_FORT_CHECK}"
)

# ── 2) Mixed C++/Fortran executable ────────────────────────────
# main_sub.f is converted to C++, driver.f and shift_sub.f stay Fortran.
# Compile native Fortran files to .o, then link with g++ to avoid
# ifort linker's for_main.o conflict.
set(GENERATED_CPP "")
foreach(S ${CPP_SRCS})
    get_filename_component(S_BASE "${S}" NAME_WE)
    list(APPEND GENERATED_CPP "${GEN_DIR}/${S_BASE}.cpp")
endforeach()
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

set(MIXED_WD "${GEN_DIR}/mixed")

# Compile native Fortran files to object files
# Split CMAKE_Fortran_FLAGS into list for correct COMMAND handling
string(REPLACE " " ";" FORT_FLAGS "${CMAKE_Fortran_FLAGS}")
set(FORT_OBJS "")
foreach(S ${NATIVE_SRCS})
    get_filename_component(S_BASE "${S}" NAME_WE)
    set(FORT_OBJ "${MIXED_WD}/${S_BASE}.f.o")
    add_custom_command(OUTPUT "${FORT_OBJ}"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${MIXED_WD}"
        COMMAND "${CMAKE_Fortran_COMPILER}" ${FORT_FLAGS} ${F2C_FORT_CHECK}
            -c "${CMAKE_CURRENT_SOURCE_DIR}/${S}"
            -o "${FORT_OBJ}"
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

# Link all objects — handle Fortran I/O runtime correctly.
# C++ provides main() so we must avoid Fortran linker injecting MAIN__.
set(ALL_OBJS ${FORT_OBJS} ${CPP_OBJS})
if(FC_COMPILER MATCHES "ifort")
    add_custom_command(OUTPUT "${CPP_EXE_DIR}/f2c_gap_local_char_len_from_dummy_cpp"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
        COMMAND "${CMAKE_Fortran_COMPILER}" -nofor-main ${ALL_OBJS}
            -o "${CPP_EXE_DIR}/f2c_gap_local_char_len_from_dummy_cpp"
            -lm -lstdc++
        DEPENDS ${ALL_OBJS}
        COMMENT "[link] gap_local_char_len_from_dummy (ifort)")
else()
    add_custom_command(OUTPUT "${CPP_EXE_DIR}/f2c_gap_local_char_len_from_dummy_cpp"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
        COMMAND "${CMAKE_CXX_COMPILER}" ${ALL_OBJS}
            -o "${CPP_EXE_DIR}/f2c_gap_local_char_len_from_dummy_cpp"
            -lm -lgfortran
        DEPENDS ${ALL_OBJS}
        COMMENT "[link] gap_local_char_len_from_dummy (gfortran)")
endif()

add_custom_target(f2c_gap_local_char_len_from_dummy_cpp ALL
    DEPENDS "${CPP_EXE_DIR}/f2c_gap_local_char_len_from_dummy_cpp")

add_dependencies(all_fortran  f2c_gap_local_char_len_from_dummy_${FC_COMPILER})
add_dependencies(all_cpp      f2c_gap_local_char_len_from_dummy_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../../cmake/alforce_test.cmake)
alforce_add_convert(gap_local_char_len_from_dummy ${FORT_SRCS})

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_local_char_len_from_dummy"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_local_char_len_from_dummy" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_local_char_len_from_dummy" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
