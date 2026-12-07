# gap_char_dummy_missing_len — C++ caller omits gfortran's hidden
# string-length argument when calling a CHARACTER-dummy subroutine that is
# project-internal (conversion batch) but stays native Fortran at runtime.
#
# sub.f90 is converted to C++; fmt.f90 (native Fortran, CHARACTER(14) OUT
# dummy, compiled with -fcheck=bounds) is linked as Fortran.  alforce generates
# sub.cpp's call to FMT_ES14_6 without the hidden length argument because it
# sees fmt.f90 in the same conversion batch, so gfortran's -fcheck=bounds
# aborts with "Actual string length is shorter than the declared one".
#
# alforce:   FAIL (runtime: Fortran error "Actual string length is shorter
#            than the declared one for dummy argument 'out' (N/14)" — the C++
#            exe aborts before printing anything)
# Fortran:   PASS (prints three 14-char values + done line)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 fmt.f90 ifs.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_char_dummy_missing_len")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_char_dummy_missing_len_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_char_dummy_missing_len_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
# Enable gfortran's character-length runtime check on the callee so the
# missing hidden length argument from the C++ caller is detected
# deterministically.
set_source_files_properties(fmt.f90 PROPERTIES COMPILE_FLAGS "-fcheck=bounds")
# Mirror MYSTRAN's -fno-automatic build so the Fortran reference executable
# hoists J to SAVE, matching the SAVE'd J in the generated sub.cpp.
set_source_files_properties(sub.f90 PROPERTIES COMPILE_FLAGS "-fno-automatic")
add_dependencies(all_fortran f2c_gap_char_dummy_missing_len_${FC_COMPILER})

# ── 2) Convert target (pipeline — sub.f90 + fmt.f90 + ifs.f90 → C++) ──
alforce_add_convert(gap_char_dummy_missing_len ${FORT_SRCS})

# ── 3) C++ executable (fmt.f90 + ifs.f90 native, driver.cpp + sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/driver.cpp" "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_char_dummy_missing_len_cpp
    ${GENERATED_CPP} fmt.f90 ifs.f90)
set_target_properties(f2c_gap_char_dummy_missing_len_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_char_dummy_missing_len_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_char_dummy_missing_len_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_char_dummy_missing_len_cpp f2c_gap_char_dummy_missing_len_convert)
add_dependencies(all_cpp f2c_gap_char_dummy_missing_len_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_char_dummy_missing_len"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_char_dummy_missing_len" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_char_dummy_missing_len" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
