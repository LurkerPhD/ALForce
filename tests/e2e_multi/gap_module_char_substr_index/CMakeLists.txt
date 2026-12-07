# gap_module_char_substr_index — subscript+substring access on a
# USE-imported external-module ALLOCATABLE CHARACTER array.
#
# sub.f90 is converted to C++; mod.f90 (defining the ALLOCATABLE CHARACTER
# array ETYPE) and driver.f90 stay native Fortran.  The generated sub.cpp
# emits `F2C_ABI_MODULE(gap_etype_mod, etype)[(j) - 1].substr(1, 4)` for
# `etype(j)(1:4)` — subscripting the Fortran descriptor with `operator[]`,
# which f2c::fortran_array does not provide (only 1-based `operator()`).
# g++ fails with "no match for 'operator[]'" — mirroring OFP3_STRN_NO_PCOMP
# `ETYPE(J)(1:4) == 'HEXA'` / `(1:5) == 'PENTA'` etc., where ETYPE comes from
# MODEL_STUF (native .f03) and every element-type substring test fails to
# compile.
#
# alforce:   FAIL (build: no match for 'operator[]' on
#                    fortran_array<fstring<8>,1>)
# Fortran:   PASS (prints Y then N)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_char_substr_index")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_char_substr_index_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_char_substr_index_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_char_substr_index_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
alforce_add_convert(gap_module_char_substr_index sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
# mod.f90 is compiled into both targets → each writes its own .mod, so the
# module directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_char_substr_index_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_module_char_substr_index_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_char_substr_index_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_char_substr_index_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_char_substr_index_cpp f2c_gap_module_char_substr_index_convert)
add_dependencies(all_cpp f2c_gap_module_char_substr_index_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_char_substr_index"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_char_substr_index" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_char_substr_index" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
