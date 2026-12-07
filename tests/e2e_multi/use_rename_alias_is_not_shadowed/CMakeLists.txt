# Multi-file test: use_rename_alias_is_not_shadowed
# A USE-rename alias must resolve to the entity it renames, and a module
# PARAMETER has no storage, so it must be inlined -- emitting the module's
# own name (`zzero`) is undeclared and does not compile.  Three files: the
# module, the unit that renames through ONLY, and a driver that calls it and
# prints, so a leaked name is a build failure here rather than a text scan.

set(FORT_SRCS p.f90 mc.f90 u.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/use_rename_alias_is_not_shadowed")

add_executable(f2c_use_rename_alias_is_not_shadowed_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_use_rename_alias_is_not_shadowed_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_use_rename_alias_is_not_shadowed_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/p.cpp" "${GEN_DIR}/mc.cpp" "${GEN_DIR}/u.cpp"
            -o "${GEN_DIR}/f2c_use_rename_alias_is_not_shadowed_cpp" -lm
    DEPENDS "${GEN_DIR}/p.cpp" "${GEN_DIR}/mc.cpp" "${GEN_DIR}/u.cpp" ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] use_rename_alias_is_not_shadowed")
add_custom_target(f2c_use_rename_alias_is_not_shadowed_cpp
    DEPENDS "${GEN_DIR}/f2c_use_rename_alias_is_not_shadowed_cpp")

add_dependencies(all_fortran f2c_use_rename_alias_is_not_shadowed_${FC_COMPILER})
add_dependencies(all_cpp     f2c_use_rename_alias_is_not_shadowed_cpp)

include(../../cmake/alforce_test.cmake)
alforce_add_convert(use_rename_alias_is_not_shadowed p.f90 mc.f90 u.f90)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "use_rename_alias_is_not_shadowed"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "use_rename_alias_is_not_shadowed" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("use_rename_alias_is_not_shadowed" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
