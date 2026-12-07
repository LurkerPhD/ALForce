# gap_module_array_whole_arg — passing a USE-imported cross-file module
# ALLOCATABLE array as a whole-array actual argument.
#
# sub.f90 is converted to C++; mod.f90 (defining the ALLOCATABLE array IV) is
# listed in f2c_convert.txt so the pipeline collects IV as an is_array global
# (→ the whole-array argument lowers to `.data()`), but mod.f90 is compiled
# natively in the mixed build, so its linker symbol is a Fortran descriptor
# (fortran_array<int,1>) with no `data()` method.  g++ fails with
# "expression cannot be used as a function" — mirroring
# EIG_LANCZOS_ARPACK_ADAPTIVE.f90 `CALL MATADD_SSS_NTERM(... I_KLL, J_KLL,
# SYM_KLL, ...)` where I_KLL/J_KLL/SYM_KLL come from SPARSE_MATRICES.
#
# alforce:   FAIL (build: expression cannot be used as a function)
# Fortran:   PASS (prints PASS)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_array_whole_arg")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_array_whole_arg_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_array_whole_arg_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_array_whole_arg_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 for type resolution + sub.f90) ──
#    mod.f90 is in the convert list so ModuleUsePass collects IV as an array
#    global; it stays native Fortran in the mixed build (see below).
alforce_add_convert(gap_module_array_whole_arg mod.f90 sub.f90)

# ── 3) C++ executable (driver + mod native, sub.cpp C++) ─
# mod.f90 is compiled natively in the mixed build even though it is in the
# convert list, mirroring Modules/SPARSE_MATRICES.f90 staying native while
# EIG_LANCZOS_ARPACK_ADAPTIVE.f90 is converted.  mod.f90 is compiled into both
# targets → each writes its own .mod, so the module directories MUST differ.
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_array_whole_arg_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_module_array_whole_arg_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_array_whole_arg_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_array_whole_arg_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_array_whole_arg_cpp f2c_gap_module_array_whole_arg_convert)
add_dependencies(all_cpp f2c_gap_module_array_whole_arg_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_array_whole_arg"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_array_whole_arg" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_array_whole_arg" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
