#!/usr/bin/env bash
# Invoked only inside the network, IPC and PID namespaces created by supervise.py.
set -eo pipefail
test "$$" -eq 1
ip link set lo up
source /opt/ros/jazzy/setup.bash
export ROS_DOMAIN_ID=73 ROS_LOCALHOST_ONLY=1 FASTDDS_BUILTIN_TRANSPORTS=UDPv4
export GZ_IP=127.0.0.1 GZ_PARTITION=nav2_bench
exec /usr/bin/python3 -B -s "$1/worker.py"
