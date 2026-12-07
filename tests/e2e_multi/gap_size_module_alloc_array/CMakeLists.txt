# gap_size_module_alloc_array — SIZE() inquiry on a USE-imported cross-file
# module ALLOCATABLE array.
#
# sub.f90 is converted to C++; mod.f90 (defining the ALLOCATABLE array ARR)
# is listed in f2c_convert.txt so the pipeline collects ARR as an array
# global and resolves its type, but mod.f90 is compiled natively in the
# mixed build, so its linker symbol is a Fortran descriptor
# (fortran_array<double,1>).  sub.cpp then calls
#   f2c::size(arr)
# with arr declared `extern f2c::fortran_array<f2c_r8, 1>`; the runtime only
# provides `f2c::size(const arr<T,N>&, int)` (array_intrinsics_v2.h) — no
# fortran_array overload (contrast f2c::allocated(), which has one).  g++
# fails with "no matching function for call to 'size(...)'" — mirroring
# UTIL/READ_L5A_UG_FOR_SUBCASE.f90 `IF (SIZE(UG_COL) < NDOFG)` where UG_COL
# comes from COL_VECS.
#
# alforce:   FAIL (build: no matching function for call to 'size(...)')
# Fortran:   PASS (prints PASS)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_size_module_alloc_array")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_size_module_alloc_array_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_size_module_alloc_array_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_size_module_alloc_array_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 for type resolution + sub.f90) ──
#    mod.f90 is in the convert list so ModuleUsePass collects ARR as an array
#    global; it stays native Fortran in the mixed build (see below).
alforce_add_convert(gap_size_module_alloc_array mod.f90 sub.f90)

# ── 3) C++ executable (driver + mod native, sub.cpp C++) ─
# mod.f90 is compiled natively in the mixed build even though it is in the
# convert list, mirroring Modules/COL_VECS.f90 staying native while
# UTIL/READ_L5A_UG_FOR_SUBCASE.f90 is converted.  mod.f90 is compiled into
# both targets → each writes its own .mod, so the module directories MUST
# differ.
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_size_module_alloc_array_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_size_module_alloc_array_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_size_module_alloc_array_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_size_module_alloc_array_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_size_module_alloc_array_cpp f2c_gap_size_module_alloc_array_convert)
add_dependencies(all_cpp f2c_gap_size_module_alloc_array_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_size_module_alloc_array"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_size_module_alloc_array" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_size_module_alloc_array" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
