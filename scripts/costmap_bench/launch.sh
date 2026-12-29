#!/usr/bin/env bash
set -eo pipefail
test "$$" -eq 1
ip link set lo up
source /opt/ros/jazzy/setup.bash
export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST FASTDDS_BUILTIN_TRANSPORTS=UDPv4
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp OPENBLAS_NUM_THREADS=1
export RCUTILS_LOGGING_USE_STDOUT=0
cmake -S . -B build -DPython3_EXECUTABLE=/usr/bin/python3
cmake --build build --parallel 2
exec /usr/bin/python3 -B -s -u worker.py
