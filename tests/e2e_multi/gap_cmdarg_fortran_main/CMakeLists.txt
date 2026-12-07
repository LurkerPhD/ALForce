# gap_cmdarg_fortran_main — GET_COMMAND_ARGUMENT broken under a Fortran main
# Extracted from benchmarks/MYSTRAN/Source/MAIN/READ_CL.f90 (stem READ_CL)
#
# Gap: converted GET_COMMAND_ARGUMENT/getarg/iargc read the C++ runtime
# globals _f2c_argc/_f2c_argv, which are only populated by the C++ weak
# `main` (f2c::init_command_args). When the executable's main program is
# still Fortran (mixed build — MYSTRAN.f90 remains Fortran), those globals
# stay 0/nullptr, so GET_COMMAND_ARGUMENT returns an empty argument.
# In MYSTRAN this made READ_CL return NC_FILNAM=0, so READ_INPUT_FILE_NAME
# fell into the interactive filename prompt and hung (benchmark TIMEOUT).
#
# Mixed-build reproduction: driver.f (Fortran main, not converted) calls
# the converted subroutine ARGPROBE, which reads argv[0]. The driver
# self-checks: PASS when the command line is visible, FAIL otherwise.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f argprobe.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_cmdarg_fortran_main")
add_executable(f2c_gap_cmdarg_fortran_main_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_cmdarg_fortran_main_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — only argprobe.f is converted) ─
alforce_add_convert(gap_cmdarg_fortran_main argprobe.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f is Fortran entry, argprobe.cpp is C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/argprobe.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build (Fortran main)
add_executable(f2c_gap_cmdarg_fortran_main_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_cmdarg_fortran_main_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_cmdarg_fortran_main_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_cmdarg_fortran_main_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_cmdarg_fortran_main_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_cmdarg_fortran_main_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_cmdarg_fortran_main"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_cmdarg_fortran_main" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_cmdarg_fortran_main" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_cmdarg_fortran_main;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
