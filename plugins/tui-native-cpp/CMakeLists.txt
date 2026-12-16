cmake_minimum_required(VERSION 3.16)
project(tobi_tui_native VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

add_executable(tobi-tui-native
    src/main.cpp
    src/inline_app.cpp
    src/fullscreen_app.cpp
    src/fullscreen_commands.cpp
    src/fullscreen_ops.cpp
    src/fullscreen_render.cpp
    src/app_state.hpp
    src/cli_options.hpp
    src/fullscreen_app.hpp
    src/inline_app.hpp
    src/json.hpp
    src/markdown.hpp
    src/ops_panels.hpp
    src/pickers.hpp
    src/rpc_client.hpp
    src/ws_client.hpp
    src/terminal.hpp
    src/themes.hpp
)

target_include_directories(tobi-tui-native PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src)

if(WIN32)
    target_link_libraries(tobi-tui-native PRIVATE user32 ws2_32)
endif()

if(MSVC)
    target_compile_options(tobi-tui-native PRIVATE /W4 /O2 /EHsc /utf-8)
    set_property(TARGET tobi-tui-native PROPERTY MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
elseif(MINGW)
    target_compile_options(tobi-tui-native PRIVATE -Wall -Wextra -O2)
    target_link_options(tobi-tui-native PRIVATE -static -static-libgcc -static-libstdc++ -pthread)
else()
    target_compile_options(tobi-tui-native PRIVATE -Wall -Wextra -O2 -pthread)
    target_link_options(tobi-tui-native PRIVATE -pthread)
endif()

set_target_properties(tobi-tui-native PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/bin"
    RUNTIME_OUTPUT_DIRECTORY_RELEASE "${CMAKE_CURRENT_SOURCE_DIR}/bin"
    RUNTIME_OUTPUT_DIRECTORY_DEBUG "${CMAKE_CURRENT_SOURCE_DIR}/bin"
)
