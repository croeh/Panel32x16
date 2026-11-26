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
)

# PIO-Header aus ws2812.pio generieren
pico_generate_pio_header(rp2350_scoreboard ${CMAKE_CURRENT_LIST_DIR}/ws2812.pio)

target_include_directories(rp2350_scoreboard PRIVATE ${CMAKE_CURRENT_LIST_DIR}/src)

target_link_libraries(rp2350_scoreboard
    pico_stdlib
    hardware_pio
    hardware_spi
    hardware_dma
)

# USB-Serial für Debug-Ausgaben aktivieren
pico_enable_stdio_usb(rp2350_scoreboard 1)
pico_enable_stdio_uart(rp2350_scoreboard 0)

# .uf2 Datei erzeugen
pico_add_extra_outputs(rp2350_scoreboard)