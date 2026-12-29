cmake_minimum_required(VERSION 3.16)
project(k7_probe LANGUAGES CXX)
find_package(ament_cmake REQUIRED)
find_package(nav2_costmap_2d REQUIRED)
find_package(nav2_util REQUIRED)
find_package(map_msgs REQUIRED)

function(configure_probe target header)
  target_compile_features(${target} PRIVATE cxx_std_17)
  # Avoid resolving the subject to the copy in the system's costmap library.
  target_compile_definitions(${target} PRIVATE Costmap2DPublisher=K7Publisher)
  target_include_directories(${target} BEFORE PRIVATE ${header}/nav2_costmap_2d/include)
  ament_target_dependencies(${target} nav2_costmap_2d nav2_util map_msgs)
endfunction()

foreach(header IN ITEMS before after)
  add_library(driver_${header} OBJECT probe.cpp)
  configure_probe(driver_${header} ${header})
  # Read actual publisher match counters without adding an observer subscription.
  target_compile_options(driver_${header} PRIVATE -fno-access-control)
endforeach()

foreach(arm IN ITEMS before after grid_only full_only)
  set(header after)
  if(arm STREQUAL "before")
    set(header before)
  endif()
  add_executable(${arm} ${arm}/nav2_costmap_2d/src/costmap_2d_publisher.cpp
    $<TARGET_OBJECTS:driver_${header}>)
  configure_probe(${arm} ${header})
endforeach()
