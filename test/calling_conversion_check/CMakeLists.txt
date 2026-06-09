cmake_minimum_required(VERSION 3.16)
project(calling_conversion_check LANGUAGES Fortran CXX)

# Paths
set(DEEPF2C_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../..")

# ═══ Version 1: Pure Fortran (main.f + func.f) ═══
add_executable(check_fortran
    main.f
    func.f
)

# ═══ Version 2: Mixed (main.f + func.cpp) ═══
# First generate func.cpp from func.f via deepf2c pipeline
set(FUNC_CPP "${CMAKE_CURRENT_BINARY_DIR}/func.cpp")
set(FUNC_H   "${CMAKE_CURRENT_BINARY_DIR}/func.h")
add_custom_command(
    OUTPUT ${FUNC_CPP} ${FUNC_H}
    COMMAND python3 ${DEEPF2C_ROOT}/run_pipeline.py
        ${CMAKE_CURRENT_SOURCE_DIR}/func.f
        --work-dir ${CMAKE_CURRENT_BINARY_DIR}/cc_work
        --output-dir ${CMAKE_CURRENT_BINARY_DIR}
        --force
    DEPENDS ${CMAKE_CURRENT_SOURCE_DIR}/func.f
    COMMENT "Converting func.f → func.cpp"
)

add_executable(check_mixed
    main.f
    ${FUNC_CPP}
)
# Include runtime headers
target_include_directories(check_mixed PRIVATE
    ${DEEPF2C_ROOT}/deepf2c
    ${CMAKE_CURRENT_BINARY_DIR}
)
set_target_properties(check_mixed PROPERTIES
    CXX_STANDARD 17
    CXX_STANDARD_REQUIRED ON
)

# ═══ Compare ═══
add_custom_target(check_all
    COMMAND echo "=== Fortran ==="
    COMMAND ./check_fortran
    COMMAND echo "=== Mixed (Fortran+C++) ==="
    COMMAND ./check_mixed
    DEPENDS check_fortran check_mixed
)
