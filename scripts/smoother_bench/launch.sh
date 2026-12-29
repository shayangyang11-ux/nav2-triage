#!/usr/bin/env bash
set -eo pipefail
test "$$" -eq 1
ip link set lo up
source /opt/ros/jazzy/setup.bash
export ROS_DOMAIN_ID=75 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST FASTDDS_BUILTIN_TRANSPORTS=UDPv4
export OPENBLAS_NUM_THREADS=1
for version in before after; do
    cmake -S "$version" -B "$version/build" -DPython3_EXECUTABLE=/usr/bin/python3
    cmake --build "$version/build" --parallel 2
done
exec /usr/bin/python3 -B -s -u worker.py
