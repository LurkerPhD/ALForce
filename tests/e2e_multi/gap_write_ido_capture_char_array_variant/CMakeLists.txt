# gap_write_ido_capture_char_array_variant — WRITE implied-DO lambda
# captures a cross-file module REAL array by value ([=]) → g++ compile
# error "capture by copy of incomplete type 'float []'".
# Discriminant variant of gap_write_ido_capture_char_array (CHARACTER
# array): the bare-C-array value-capture bug is element-type independent,
# so the fix must be generic, not CHARACTER-specific.
#
# mod.f90 (module defining RV(0:49)) and subs.f90 (consumer writing it via
# implied-DO) are converted; driver.f stays native Fortran (the program).
# Cross-file conversion makes subs.cpp reference the raw C array extern
# f2c_real F2C_ABI_MODULE(gap_vmod, rv)[] inside a [=] lambda.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f mod.f90 subs.f90)

# ── Read f2c_convert.txt ──────────────────────────────────────
set(CONVERT_LIST "${CMAKE_CURRENT_SOURCE_DIR}/f2c_convert.txt")
set(CONVERT_FILES "")
if(EXISTS "${CONVERT_LIST}")
    file(STRINGS "${CONVERT_LIST}" CONVERT_FILES REGEX "^[^#].+")
endif()

set(CPP_SRCS "")
set(NATIVE_SRCS "")
foreach(S ${FORT_SRCS})
    get_filename_component(S_NAME "${S}" NAME)
    list(FIND CONVERT_FILES "${S_NAME}" _idx)
    if(_idx GREATER -1)
        list(APPEND CPP_SRCS "${S}")
    else()
        list(APPEND NATIVE_SRCS "${S}")
    endif()
endforeach()

message(STATUS "  gap_write_ido_capture_char_array_variant: C++=${CPP_SRCS}  native=${NATIVE_SRCS}")

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_write_ido_capture_char_array_variant")
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran executable ────────────────────────────────────
add_executable(f2c_gap_write_ido_capture_char_array_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_write_ido_capture_char_array_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)

# ── 2) Convert target (mod.f90 + subs.f90 — both converted so the
#       cross-file module array reference reproduces) ─────────
alforce_add_convert(gap_write_ido_capture_char_array_variant mod.f90 subs.f90)

# ── 3) C++ executable: Fortran driver + mod.cpp + subs.cpp.
#       subs.cpp captures the raw C array rv by value in the
#       implied-DO lambda → compile error. ────────────────────
set(GENERATED_CPP
    "${GEN_DIR}/mod.cpp"
    "${GEN_DIR}/subs.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_write_ido_capture_char_array_variant_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_write_ido_capture_char_array_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_write_ido_capture_char_array_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_write_ido_capture_char_array_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_write_ido_capture_char_array_variant_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_write_ido_capture_char_array_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_write_ido_capture_char_array_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_write_ido_capture_char_array_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_write_ido_capture_char_array_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
