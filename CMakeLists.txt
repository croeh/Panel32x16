# == DO NOT EDIT THE FOLLOWING LINES for the Raspberry Pi Pico VS Code Extension to work ==
if(WIN32)
    set(USERHOME $ENV{USERPROFILE})
else()
    set(USERHOME $ENV{HOME})
endif()
set(sdkVersion 2.3.0)
set(toolchainVersion 15_2_Rel1)
set(picotoolVersion 2.3.0)
set(picoVscode ${USERHOME}/.pico-sdk/cmake/pico-vscode.cmake)
if (EXISTS ${picoVscode})
    include(${picoVscode})
endif()
# ====================================================================================
cmake_minimum_required(VERSION 3.13)

# RP2350 (Pico 2 Architektur) festlegen
set(PICO_PLATFORM rp2350)
set(PICO_BOARD pico2)

include(pico_sdk_import.cmake)

project(rp2350_scoreboard C CXX ASM)
set(CMAKE_C_STANDARD 11)
set(CMAKE_CXX_STANDARD 17)

pico_sdk_init()

add_executable(rp2350_scoreboard
    src/main.cpp
    src/protocol.cpp
    src/matrix.cpp
    src/w5500_udp.cpp
    src/siebenSeg.cpp
    src/console.cpp
    src/panels.cpp
)

# SIEBENSEG_TEST: Testfunktion 7-Segment (Befehle über USB). Abschalten: cmake -B build -DSIEBENSEG_TEST=OFF
option(SIEBENSEG_TEST "Testfunktion 7-Segment-Anzeige (USB-Befehle seg/log)" ON)
if(SIEBENSEG_TEST)
    target_sources(rp2350_scoreboard PRIVATE src/siebenSeg_test.cpp)
    target_compile_definitions(rp2350_scoreboard PRIVATE SIEBENSEG_TEST=1)
    message(STATUS "SIEBENSEG_TEST: an")
endif()

# PIO-Header aus ws2812.pio generieren (für VS Code Completion)
# Doppelte Labels warnen - sie sind irrelevant für den Build
set(PICO_GENERATE_PIO_HEADER_ERROR "ignore")
pico_generate_pio_header(rp2350_scoreboard ${CMAKE_CURRENT_LIST_DIR}/ws2812.pio)

target_include_directories(rp2350_scoreboard PRIVATE ${CMAKE_CURRENT_LIST_DIR}/src)

target_link_libraries(rp2350_scoreboard
    pico_stdlib
    pico_unique_id
    hardware_pio
    hardware_spi
    hardware_dma
)

# USB-Serial für Debug-Ausgaben aktivieren
pico_enable_stdio_usb(rp2350_scoreboard 1)
pico_enable_stdio_uart(rp2350_scoreboard 0)

# .uf2 Datei erzeugen
pico_add_extra_outputs(rp2350_scoreboard)