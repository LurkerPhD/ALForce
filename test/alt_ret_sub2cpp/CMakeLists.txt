# Test: alt_ret_sub2cpp — sub.f converted to C++, main.f stays Fortran
# Tests ABI compatibility: Fortran caller → C++ callee with alternate return.

set(FORT_SRCS main.f sub.f)

# ── Read f2c_convert.txt ───────────────────────────────────────
set(CONVERT_LIST "${CMAKE_CURRENT_SOURCE_DIR}/f2c_convert.txt")
set(CONVERT_FILES "")
if(EXISTS "${CONVERT_LIST}")
    file(STRINGS "${CONVERT_LIST}" CONVERT_FILES REGEX "^[^#].+")
endif()

# Separate: converted vs native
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

message(STATUS "  alt_ret_sub2cpp: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/alt_ret_sub2cpp")
get_filename_component(PROJ_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../.." ABSOLUTE)

# ── 1) Fortran executable (reference) ──────────────────────────
add_executable(f2c_alt_ret_sub2cpp_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_alt_ret_sub2cpp_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Mixed C++/Fortran executable ────────────────────────────
set(GENERATED_CPP "")
foreach(S ${CPP_SRCS})
    get_filename_component(S_BASE "${S}" NAME_WE)
    list(APPEND GENERATED_CPP "${GEN_DIR}/${S_BASE}.cpp")
endforeach()
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_alt_ret_sub2cpp_cpp ${GENERATED_CPP} ${NATIVE_SRCS})
set_target_properties(f2c_alt_ret_sub2cpp_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_alt_ret_sub2cpp_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/deepf2c"
    "${F2C_PROJ_ROOT}/deepf2c/runtime/eigen3"
)
target_link_libraries(f2c_alt_ret_sub2cpp_cpp PRIVATE m stdc++)

add_dependencies(all_fortran  f2c_alt_ret_sub2cpp_${FC_COMPILER})
add_dependencies(all_cpp      f2c_alt_ret_sub2cpp_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../cmake/deepf2c_test.cmake)
deepf2c_add_convert(alt_ret_sub2cpp main.f sub.f)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
add_test(NAME "alt_ret_sub2cpp"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/test/cmake/f2c_diff.py"
        --name "alt_ret_sub2cpp" --fc "${FC_COMPILER}")
set_tests_properties("alt_ret_sub2cpp" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
