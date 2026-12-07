# mod_array_desc_read — USE-imported external-module explicit-shape arrays as
# the SOURCE of DESCENDING-stride section READS:
#   b = a(9:1:-2)    1-D, 1-based module array
#   d = c(9:1:-2)    1-D, 0-based module array
#   e = m(9:1:-2, 3) 2-D column (descending rows)
# The converted unit sub.f90 lowers each to f2c::raw_array_slice over the bare
# C-array module storage.  Root #2 Change 4: the 1-D helper's `lo > hi` empty
# gate and ascending-only stride walk returned empty/garbage for a legal
# negative step; the rank>=2 read delegated to the ascending-only
# _raw_section_walk and was empty too.  mod.f90 stays native Fortran in the
# C++ executable (module storage defined by the Fortran compiler); sub.f90 is
# the converted stem.  This is an expected-PASS test (diff = Fortran vs C++).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/mod_array_desc_read")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_mod_array_desc_read_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_mod_array_desc_read_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_mod_array_desc_read_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 for type resolution only,
#        sub.f90 → C++) ───────────────────────────────────────
alforce_add_convert(mod_array_desc_read mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_mod_array_desc_read_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_mod_array_desc_read_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_mod_array_desc_read_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_mod_array_desc_read_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_mod_array_desc_read_cpp f2c_mod_array_desc_read_convert)
add_dependencies(all_cpp f2c_mod_array_desc_read_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "mod_array_desc_read"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "mod_array_desc_read" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("mod_array_desc_read" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
