cmake_minimum_required(VERSION 3.16)
project(smoother_bench LANGUAGES CXX)

find_package(ament_cmake REQUIRED)
find_package(nav2_util REQUIRED)
find_package(geometry_msgs REQUIRED)
find_package(rclcpp REQUIRED)
find_package(rclcpp_components REQUIRED)

add_executable(smoother src/main.cpp src/velocity_smoother.cpp)
target_compile_features(smoother PRIVATE cxx_std_17)
target_include_directories(smoother BEFORE PRIVATE include)
ament_target_dependencies(smoother nav2_util geometry_msgs rclcpp rclcpp_components)
