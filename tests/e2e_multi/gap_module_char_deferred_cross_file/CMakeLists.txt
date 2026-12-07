# gap_module_char_deferred_cross_file — module-level deferred-length
# allocatable character declared in its own module file (SCONTR_M) and
# ALLOCATE(CHARACTER(LEN(x)) :: var)'d from another file
# (COUNTER_INIT_M), mirroring MYSTRAN Modules/SCONTR.f03 + UTIL/COUNTER_INIT.f90.
#
# alforce lowers the module-level CHARACTER(:), ALLOCATABLE to
# f2c::fstring<1> (deferred flag lost on the module-variable path), so the
# consumer's ALLOCATE lowering `counter_prefix.resize(f2c::len(prefix))`
# fails to compile: 'class f2c::fstring<1>' has no member named 'resize'.
#
# Fortran:   PASS (prints 5 HELLO)
# alforce:   FAIL (C++ build fails in counter_init_m.cpp)
#
# All three files are converted to C++ (full-project conversion mode), the
# same as the MYSTRAN edd pipeline converts SCONTR.f03 + COUNTER_INIT.f90
# together; the cross-file USE path applies.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS scontr_m.f90 counter_init_m.f90 driver_m.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_char_deferred_cross_file")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_char_deferred_cross_file_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_char_deferred_cross_file_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_char_deferred_cross_file_${FC_COMPILER})

# ── 2) Convert target (pipeline — ALL files → C++) ─────────────
alforce_add_convert(gap_module_char_deferred_cross_file
    scontr_m.f90 counter_init_m.f90 driver_m.f90)

# ── 3) C++ executable (all .cpp) ───────────────────────────────
set(GENERATED_CPP
    "${GEN_DIR}/scontr_m.cpp"
    "${GEN_DIR}/counter_init_m.cpp"
    "${GEN_DIR}/driver_m.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_char_deferred_cross_file_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_module_char_deferred_cross_file_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_module_char_deferred_cross_file_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_char_deferred_cross_file_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_char_deferred_cross_file_cpp f2c_gap_module_char_deferred_cross_file_convert)
add_dependencies(all_cpp f2c_gap_module_char_deferred_cross_file_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_char_deferred_cross_file"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_char_deferred_cross_file" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_char_deferred_cross_file" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
