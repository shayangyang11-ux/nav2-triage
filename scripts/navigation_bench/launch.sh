#!/usr/bin/env bash
set -eo pipefail
test "$$" -eq 1
ip link set lo up
source /opt/ros/jazzy/setup.bash
export ROS_DOMAIN_ID=74 ROS_LOCALHOST_ONLY=1 FASTDDS_BUILTIN_TRANSPORTS=UDPv4
export GZ_IP=127.0.0.1 GZ_PARTITION=nav2_corridor
export LIBGL_ALWAYS_SOFTWARE=1 EGL_PLATFORM=surfaceless LP_NUM_THREADS=2 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
exec /usr/bin/python3 -B -s -u "$1/worker.py"
