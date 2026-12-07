# gap_size_module_fixed_array — SIZE() inquiry (with explicit DIM) on a
# USE-imported cross-file module FIXED-SIZE array.
#
# sub.f90 is converted to C++; mod.f90 (defining the fixed-size array ARR)
# is listed in f2c_convert.txt so the pipeline collects ARR as an array
# global and resolves its type, but mod.f90 is compiled natively in the
# mixed build.  The generated header then declares
#   extern f2c_r8 F2C_ABI_MODULE(gap_size_fixed_mod, arr)[12 * 12];
# (a plain C array — unlike a file-local module array which becomes
# f2c::arr<f2c_r8,2>, and unlike an ALLOCATABLE module array which becomes
# f2c::fortran_array).  sub.cpp calls
#   f2c::size(arr, 1) / f2c::size(arr, 2)
# and the runtime only provides f2c::size overloads for arr<T,N> and
# fortran_array<T,Rank> — no plain-C-array overload.  g++ fails with
# "no matching function for call to 'size(double [144], int)'", mirroring
# LK1/L1C/ELEM_TRANSFORM_LBG.f90 `SIZE(KEO_BUSH, 1)` / `SIZE(KEO_BUSH, 2)`
# where KEO_BUSH(12,12) comes from MODEL_STUF.
#
# alforce:   FAIL (build: no matching function for call to 'size(...)')
# Fortran:   PASS (prints PASS)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_size_module_fixed_array")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_size_module_fixed_array_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_size_module_fixed_array_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_size_module_fixed_array_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 for type resolution + sub.f90) ──
#    mod.f90 is in the convert list so ModuleUsePass collects ARR as an array
#    global; it stays native Fortran in the mixed build (see below).
alforce_add_convert(gap_size_module_fixed_array mod.f90 sub.f90)

# ── 3) C++ executable (driver + mod native, sub.cpp C++) ─
# mod.f90 is compiled natively in the mixed build even though it is in the
# convert list, mirroring Modules/MODEL_STUF.f03 staying native while
# LK1/L1C/ELEM_TRANSFORM_LBG.f90 is converted.  mod.f90 is compiled into
# both targets → each writes its own .mod, so the module directories MUST
# differ.
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_size_module_fixed_array_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_size_module_fixed_array_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_size_module_fixed_array_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_size_module_fixed_array_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_size_module_fixed_array_cpp f2c_gap_size_module_fixed_array_convert)
add_dependencies(all_cpp f2c_gap_size_module_fixed_array_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_size_module_fixed_array"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_size_module_fixed_array" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_size_module_fixed_array" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
