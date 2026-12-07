# gap_module_param_array_extent — a LOCAL automatic array whose explicit-shape
# extent references a USE ... ONLY imported module PARAMETER constant.
#
# sub.f90 is converted to C++; mod.f90 (the module defining the PARAMETER `n`)
# and driver.f90 stay native Fortran.  The generated sub.cpp emits the local
# array extent as a mangled F2C_ABI_MODULE(...) reference with no matching
# extern declaration → BUILD_FAIL, mirroring MAXREQ_OGEL.cpp emitting
# nreq_el(F2C_ABI_MODULE(scontr, metype), 15) for NREQ_EL(METYPE,0:15).
#
# alforce:   FAIL (build: '__gap_par_extent_mod_MOD_n' was not declared)
# Fortran:   PASS (prints PASS)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_param_array_extent")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_param_array_extent_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_param_array_extent_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_param_array_extent_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
alforce_add_convert(gap_module_param_array_extent sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
# mod.f90 is compiled into both targets → each writes its own .mod, so the
# module directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_param_array_extent_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_module_param_array_extent_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_param_array_extent_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_param_array_extent_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_param_array_extent_cpp f2c_gap_module_param_array_extent_convert)
add_dependencies(all_cpp f2c_gap_module_param_array_extent_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_param_array_extent"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_param_array_extent" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_param_array_extent" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
