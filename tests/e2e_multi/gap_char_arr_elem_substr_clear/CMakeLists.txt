# gap_char_arr_elem_substr_clear — `ETYPE(NELE)(1:) = ' '` substring-clear of
# ONE element of a 1-D allocatable MODULE character array (USE-imported) is
# lowered to `etype.slice(f2c::range{1, 0}) = " "` which wipes the WHOLE
# array.  Mirrors BD_CPENTA.f90 (MYSTRAN LK1/L1A-BD) + MODEL_STUF.f03; the
# failing benchmark is "vic/1/NAS S30 corner stress strain wedge6.bdf"
# (*ERROR 1403: ELEMENT TYPE NOT VALID, 21 diffs).
#
# bd_like.f90 is converted to C++; mod.f90 (defining etype) and driver.f90
# stay native Fortran — exactly the mixed-build layout of the MYSTRAN binary
# where BD_CPENTA.cpp links against the native MODEL_STUF module array.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 bd_like.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_char_arr_elem_substr_clear")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_char_arr_elem_substr_clear_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_char_arr_elem_substr_clear_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_char_arr_elem_substr_clear_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 + bd_like.f90 → C++,
#        per f2c_convert.txt; driver.f90 stays native) ──────────
alforce_add_convert(gap_char_arr_elem_substr_clear ${FORT_SRCS})

# ── 3) C++ executable (driver.f90 + mod.f90 native, bd_like.cpp C++) ─
# mod.f90 is compiled into both targets → each writes its own .mod, so the
# module directories MUST differ or ninja reports "multiple rules generate".
# mod.f90 also goes through alforce (so bd_like.cpp sees the ETYPE symbol
# definition) but only bd_like.cpp joins this executable; the module symbol
# is provided by the native-compiled mod.f90, like MODEL_STUF.f03 in MYSTRAN.
set(GENERATED_CPP "${GEN_DIR}/bd_like.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_char_arr_elem_substr_clear_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_char_arr_elem_substr_clear_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_char_arr_elem_substr_clear_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_char_arr_elem_substr_clear_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_char_arr_elem_substr_clear_cpp f2c_gap_char_arr_elem_substr_clear_convert)
add_dependencies(all_cpp f2c_gap_char_arr_elem_substr_clear_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_char_arr_elem_substr_clear"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_char_arr_elem_substr_clear" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_char_arr_elem_substr_clear" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
