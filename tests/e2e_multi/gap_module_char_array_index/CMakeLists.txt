# gap_module_char_array_index — module GAP_M (mod.f90) declares a fixed-length
# CHARACTER array ELMTYP(3) and, for contrast, an INTEGER array NUM_SEI(3).
# sub.f90 USE-imports both and accesses them by subscript, mirroring ELMDAT1.f90:
#   USE MODEL_STUF, ONLY: ... ELMTYP ... ETYPE ... NUM_SEi ...
#   TYPE = ETYPE(INT_ELEM_ID)   /   IF (ELMTYP(J) == TYPE)
# alforce emits the INTEGER module array correctly as
#   F2C_ABI_MODULE(gap_m, num_sei)[i-1]
# but the CHARACTER module array is emitted as a function call
#   F2C_ABI_PROC(elmtyp)(...)   with `extern f2c::fstring<8> F2C_ABI_MODULE(gap_m, elmtyp)`
# → the generated sub.cpp references undeclared `elmtyp_` → BUILD_FAIL.
#
# mod.f90 stays native Fortran in the mixed build (mirrors MODEL_STUF.f03),
# while sub.f90 is converted to C++ (mirrors ELMDAT1.f90).
#
# alforce:   FAIL (build: 'elmtyp_' not declared / undefined)
# Fortran:   PASS (prints "1 BAR     / 2 BEAM    / 3 BUSH    ")

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_char_array_index")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_char_array_index_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_char_array_index_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_char_array_index_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 + sub.f90 → C++) ──────
#    Both files are passed to the pipeline so the module symbol table is
#    populated (mirrors MODEL_STUF.f03 + ELMDAT1.f90 being converted together).
alforce_add_convert(gap_module_char_array_index mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
#    mod.f90 stays native Fortran in the mixed build even though it is in the
#    convert list, mirroring the production mixed build (MODEL_STUF stays .f03).
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_char_array_index_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_module_char_array_index_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_char_array_index_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_char_array_index_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_char_array_index_cpp f2c_gap_module_char_array_index_convert)
add_dependencies(all_cpp f2c_gap_module_char_array_index_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_char_array_index"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_char_array_index" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_char_array_index" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
