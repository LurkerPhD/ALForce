# Multi-file test: multi_common
# Tests COMMON block sharing across multiple .f files.
#
# Targets:
#   f2c_multi_common_fortran   — compile all .f with gfortran
#   f2c_multi_common_cpp       — mixed compilation (set.f → C++, rest stay Fortran)
#
# Conversion (Fortran → C++) is done by run.py directly.
# f2c_convert.txt lists which files are converted; the rest remain as native Fortran.
#
# Mixed compilation flow:
#   1. Generated set.cpp (+ common_blocks.cpp) compiled with g++ → .o
#   2. main.f and show.f compiled with Fortran compiler into a static lib
#   3. Everything linked with Fortran compiler (handles MAIN__ entry point)

# ── Source files ──────────────────────────────────────────────
set(FORT_SRCS main.f set.f show.f)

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

message(STATUS "  multi_common: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/multi_common")

# Project root  (test/multi_common → test → f2c)
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran executable (all files as Fortran) ─────────────
add_executable(f2c_multi_common_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_multi_common_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${FORT_EXE_DIR}"
)

# ── 2) Fortran static library (unconverted files only) ───────
if(NATIVE_SRCS)
    add_library(f2c_multi_common_fortlib STATIC ${NATIVE_SRCS})
    set_target_properties(f2c_multi_common_fortlib PROPERTIES
        ARCHIVE_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/multi_common_fortlib"
        POSITION_INDEPENDENT_CODE ON
    )
endif()

# ── 3) C++ executable (mixed: C++ + Fortran static lib) ─────
set(CPP_TARGET "${CPP_EXE_DIR}/f2c_multi_common_cpp")
file(GLOB_RECURSE RUNTIME_HDRS "${PROJ_ROOT}/deepf2c/runtime/*.h")

if(NATIVE_SRCS)
    # Mixed compilation: compile .cpp with g++, link with Fortran compiler
    # (resolves MAIN__ and pulls in Fortran runtime automatically).
    set(FORTLIB_PATH "${CMAKE_BINARY_DIR}/multi_common_fortlib/${CMAKE_STATIC_LIBRARY_PREFIX}f2c_multi_common_fortlib${CMAKE_STATIC_LIBRARY_SUFFIX}")
    set(CPP_OBJ_DIR "${CMAKE_BINARY_DIR}/multi_common_cpp_obj")
    set(CPP_OBJ_SET   "${CPP_OBJ_DIR}/set.o")
    set(CPP_OBJ_BLOCKS "${CPP_OBJ_DIR}/common_blocks.o")
    add_custom_command(
        OUTPUT "${CPP_TARGET}"
        DEPENDS f2c_multi_common_fortlib ${RUNTIME_HDRS}
        COMMAND ${CMAKE_COMMAND} -E make_directory "${CPP_OBJ_DIR}"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${CPP_EXE_DIR}"
        COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g
                -I"${GEN_DIR}" -I"${PROJ_ROOT}/deepf2c"
                -c "${GEN_DIR}/set.cpp"
                -o "${CPP_OBJ_SET}"
        COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g
                -I"${GEN_DIR}" -I"${PROJ_ROOT}/deepf2c"
                -c "${GEN_DIR}/common_blocks.cpp"
                -o "${CPP_OBJ_BLOCKS}"
        COMMAND ${CMAKE_Fortran_COMPILER}
                "${CPP_OBJ_SET}" "${CPP_OBJ_BLOCKS}" "${FORTLIB_PATH}"
                -o "${CPP_TARGET}" -lm -lstdc++
        COMMENT "[c++/fort] multi_common (mixed)"
        VERBATIM
    )
else()
    # Pure C++ (all files converted, no native Fortran)
    set(RSP_FILE "${GEN_DIR}/sources.rsp")
    add_custom_command(
        OUTPUT "${CPP_TARGET}"
        DEPENDS ${RUNTIME_HDRS}
        COMMAND ${CMAKE_COMMAND} -E make_directory "${CPP_EXE_DIR}"
        COMMAND bash -c "ls \"${GEN_DIR}\"/*.cpp 2>/dev/null | sort > \"${RSP_FILE}\""
        COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g
                -I"${GEN_DIR}" -I"${PROJ_ROOT}/deepf2c"
                "@${RSP_FILE}"
                -o "${CPP_TARGET}" -lm
        COMMENT "[c++] multi_common"
        VERBATIM
    )
endif()
add_custom_target(f2c_multi_common_cpp DEPENDS "${CPP_TARGET}")

# Wire into parent aggregate targets
add_dependencies(all_fortran  f2c_multi_common_${FC_COMPILER})
add_dependencies(all_cpp      f2c_multi_common_cpp)

# Wire into parent aggregate targets
add_dependencies(all_fortran  f2c_multi_common_${FC_COMPILER})
add_dependencies(all_cpp      f2c_multi_common_cpp)
