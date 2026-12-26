# This file is included from src/CMakeLists.txt.
list(APPEND MARVEL_SOURCES "lines/api.cpp" "lines/renderer.cpp")
if(WIN32)
    find_program(LINES_FXC fxc HINTS
        "$ENV{WindowsSdkDir}/bin/$ENV{WindowsSDKVersion}/x64"
        "C:/Program Files (x86)/Windows Kits/10/bin/${CMAKE_VS_WINDOWS_TARGET_PLATFORM_VERSION}/x64")
    if(NOT LINES_FXC)
        message(FATAL_ERROR "Install the Windows SDK with fxc.exe or set LINES_FXC")
    endif()
    foreach(entry vs ps coverVS coverPS)
        string(TOLOWER "${entry}" stage)
        string(REGEX REPLACE "^cover" "" stage "${stage}")
        set(header "${CMAKE_CURRENT_BINARY_DIR}/lines_${entry}.h")
        add_custom_command(OUTPUT "${header}"
            COMMAND "${LINES_FXC}" /nologo /O3 /T "${stage}_5_0" /E "${entry}"
                    /Fh "${header}" /Vn "lines_${entry}" "${CMAKE_CURRENT_SOURCE_DIR}/lines/lines.hlsl"
            DEPENDS lines/lines.hlsl VERBATIM)
        list(APPEND MARVEL_SOURCES "${header}")
    endforeach()
    list(APPEND MARVEL_INCLUDE_DIR "${CMAKE_CURRENT_BINARY_DIR}")
    list(APPEND MARVEL_SOURCES "lines/dx11.cpp")
endif()
