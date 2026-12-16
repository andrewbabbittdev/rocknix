# SPDX-License-Identifier: GPL-3.0-or-later

cmake_minimum_required(VERSION 3.22)
project(peanuts_text_input LANGUAGES CXX)

find_package(Qt6 REQUIRED COMPONENTS Widgets)
add_executable(peanuts-text-input main.cpp)
target_link_libraries(peanuts-text-input PRIVATE Qt6::Widgets)
add_executable(peanuts-prepare-progress ../prepare-progress.cpp)
target_link_libraries(peanuts-prepare-progress PRIVATE Qt6::Widgets)
