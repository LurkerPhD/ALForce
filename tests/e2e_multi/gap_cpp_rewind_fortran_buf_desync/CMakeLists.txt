# gap_cpp_rewind_fortran_buf_desync — C++ REWIND on an adopted Fortran unit
# desyncs the shared kernel fd offset from libgfortran's in-memory read buffer.
#
# Sources:
#   driver.f90   (native Fortran) — OPEN, formatted READ, calls DO_REWIND, then
#                re-reads to EOF / parses last line without trailing newline.
#   rewinder.f90 (converted to C++) — executes REWIND(U).
#
# Targets:
#   f2c_gap_cpp_rewind_fortran_buf_desync_<fc> — all-Fortran reference
#   f2c_gap_cpp_rewind_fortran_buf_desync_cpp  — driver.f90 native Fortran +
#                                                rewinder.cpp C++

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 rewinder.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_cpp_rewind_fortran_buf_desync")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_cpp_rewind_fortran_buf_desync_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_cpp_rewind_fortran_buf_desync_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)
add_dependencies(all_fortran f2c_gap_cpp_rewind_fortran_buf_desync_${FC_COMPILER})

# ── 2) Convert target (reads f2c_convert.txt -> only rewinder.f90) ──
alforce_add_convert(gap_cpp_rewind_fortran_buf_desync ${FORT_SRCS})

# ── 3) C++ mixed executable (driver.f90 native, rewinder.cpp C++) ──
set(GENERATED_CPP "${GEN_DIR}/rewinder.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_cpp_rewind_fortran_buf_desync_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_cpp_rewind_fortran_buf_desync_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_cpp_rewind_fortran_buf_desync_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_cpp_rewind_fortran_buf_desync_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS}
)
add_dependencies(f2c_gap_cpp_rewind_fortran_buf_desync_cpp
    f2c_gap_cpp_rewind_fortran_buf_desync_convert)
add_dependencies(all_cpp f2c_gap_cpp_rewind_fortran_buf_desync_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_cpp_rewind_fortran_buf_desync"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_cpp_rewind_fortran_buf_desync" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_cpp_rewind_fortran_buf_desync" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
