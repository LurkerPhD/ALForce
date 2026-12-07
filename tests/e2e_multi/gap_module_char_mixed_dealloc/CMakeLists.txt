# gap_module_char_mixed_dealloc — mixed-build ABI conflict on a module-level
# deferred-length ALLOCATABLE CHARACTER shared between a C++-converted
# subroutine and a native-Fortran DEALLOCATE.
#
# Source: benchmarks/MYSTRAN/Source/UTIL/COUNTER_INIT.f90 (edd cycle stem
# COUNTER_INIT, UTIL/) + Modules/SCONTR.f03 + UTIL/COUNTER_PROGRESS.f90.
# Prod failure: CRASHED 103_one_subcase.bdf — counter_init_ aborts with
# std::length_error inside counter_prefix.resize() on the second call.
#
# Root cause: COUNTER_INIT.cpp accesses __scontr_MOD_counter_prefix (native
# Fortran descriptor, SCONTR.f03 stays Fortran) as f2c::fstring_dyn
# (std::string).  The layouts coincide in the first 16 bytes, so the first
# ALLOCATE/assign works and the native side reads it correctly; but the
# native Fortran DEALLOCATE (COUNTER_PROGRESS.f90) resets the descriptor
# fields and corrupts the std::string internals, so the next resize() reads
# a garbage length -> std::length_error -> abort.
#
# Fortran:   PASS (prints OK LEN= 5 PREFIX=WORLD, exit 0)
# alforce:   FAIL (mixed C++ exe crashes in counter_init_m.cpp resize)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver_m.f90 counter_init_m.f90 dealloc_m.f90 scontr_m.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_char_mixed_dealloc")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_char_mixed_dealloc_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_char_mixed_dealloc_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_char_mixed_dealloc_${FC_COMPILER})

# ── 2) Convert target (pipeline — scontr_m.f90 for type resolution + counter_init_m.f90) ──
#    scontr_m.f90 is in the convert list so ModuleUsePass resolves
#    COUNTER_PREFIX as fstring_dyn; it stays native Fortran in the mixed
#    build (see below), mirroring Modules/SCONTR.f03 staying native while
#    UTIL/COUNTER_INIT.f90 is converted.
alforce_add_convert(gap_module_char_mixed_dealloc scontr_m.f90 counter_init_m.f90)

# ── 3) C++ executable (driver + scontr_m + dealloc_m native, counter_init_m.cpp C++) ─
# scontr_m.f90 is compiled into both targets -> each writes its own .mod,
# so the module directories MUST differ.
set(GENERATED_CPP "${GEN_DIR}/counter_init_m.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_char_mixed_dealloc_cpp
    driver_m.f90 ${GENERATED_CPP} dealloc_m.f90 scontr_m.f90)
set_target_properties(f2c_gap_module_char_mixed_dealloc_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_char_mixed_dealloc_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_char_mixed_dealloc_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_char_mixed_dealloc_cpp f2c_gap_module_char_mixed_dealloc_convert)
add_dependencies(all_cpp f2c_gap_module_char_mixed_dealloc_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_char_mixed_dealloc"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_char_mixed_dealloc" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_char_mixed_dealloc" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
