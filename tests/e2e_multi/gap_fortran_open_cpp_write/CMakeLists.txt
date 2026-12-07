# gap_fortran_open_cpp_write — mixed-build: Fortran OPENs unit 7, converted
# C++ WRITER writes to it (MYSTRAN EIG_LANCZOS_ARPACK_ADAPTIVE F06/ERR pattern)
# Source: benchmarks/MYSTRAN/Source/LK4/EIG_LANCZOS_ARPACK_ADAPTIVE.f90
# Prod cycle: LK4/EIG_LANCZOS_ARPACK_ADAPTIVE  Failure: DIFF
# Root cause: unit_manager.h get_fp() only syncs units 5/6 with the
# gfortran runtime.  A unit opened by Fortran (MYSTRAN F06=7, ERR=3) is
# unknown to the C++ UnitManager → f2c::write(7, ...) gets fp==nullptr →
# write_builder silently discards the record.  MYSTRAN's EIG routine writes
# the ADAPTIVE LANCZOS info block (fmt 1033/1040) and ERROR 9776 to F06/ERR;
# all are lost → benchmark EB-GUYAN-03-LANCZOS DIFF (6 lines).
#
# main.f (Fortran) OPENs unit 7 on out.txt and drives WRITER (converted to
# C++), then rewinds and reads back.  Pure-Fortran build prints PASS (record
# present); the mixed build's C++ WRITE(7) is silently dropped → READ hits
# EOF → prints FAIL.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f writer.f)

# ── 1) Fortran executable (reference) ────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_fortran_open_cpp_write")
add_executable(f2c_gap_fortran_open_cpp_write_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_fortran_open_cpp_write_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — only writer.f to C++) ────
alforce_add_convert(gap_fortran_open_cpp_write writer.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (main.f Fortran, writer.cpp C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/writer.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_fortran_open_cpp_write_cpp main.f ${GENERATED_CPP})
set_target_properties(f2c_gap_fortran_open_cpp_write_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_fortran_open_cpp_write_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_fortran_open_cpp_write_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_fortran_open_cpp_write_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_fortran_open_cpp_write_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_fortran_open_cpp_write"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_fortran_open_cpp_write" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_fortran_open_cpp_write" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_fortran_open_cpp_write;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
