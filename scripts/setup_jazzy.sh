#!/usr/bin/env bash
# NT-014-C3. Only install and install-full change packages. Use a regular Ubuntu user.
set -eo pipefail
mode=${1:-check}
profile=base
if [[ "$mode" == *-full ]]; then
    profile=full
    mode=${mode%-full}
fi
case "$mode" in
    install|check|list) ;;
    *) echo 'Usage: bash scripts/setup_jazzy.sh [list|install|check|list-full|install-full|check-full]' >&2; exit 2 ;;
esac

packages=(
    ros-jazzy-ros-base ros-jazzy-navigation2 ros-jazzy-nav2-bringup
    ros-jazzy-nav2-collision-monitor ros-jazzy-ros-gz ros-jazzy-gz-sim-vendor
    ros-jazzy-rosbag2-storage-mcap ros-dev-tools
    build-essential cmake git python3-venv
)
ros_packages=(nav2_collision_monitor nav2_bringup ros_gz_sim ros_gz_bridge gz_sim_vendor rosbag2_storage_mcap)
if [[ "$profile" == full ]]; then
    # Explicitly include tools used for inspecting simulation, TF, graphs and recordings.
    packages+=(
        ros-jazzy-desktop ros-jazzy-rviz2 ros-jazzy-rqt-graph ros-jazzy-tf2-tools
        ros-jazzy-rosbag2 ros-jazzy-ros-gz-sim ros-jazzy-ros-gz-bridge
        ros-jazzy-nav2-minimal-tb3-sim ros-jazzy-slam-toolbox
        ros-jazzy-robot-state-publisher ros-jazzy-xacro
        gdb ninja-build python3-dev
    )
    ros_packages+=(rviz2 rqt_graph tf2_tools rosbag2 nav2_minimal_tb3_sim slam_toolbox robot_state_publisher xacro)
fi
if [[ "$mode" == list ]]; then
    printf '%s\n' "${packages[@]}"
    exit 0
fi
fail() { printf 'STOP  %s\n' "$*" >&2; exit 1; }
[[ -r /etc/os-release ]] || fail "Expected Ubuntu 24.04"
source /etc/os-release
[[ "$ID" == ubuntu && "$VERSION_ID" == 24.04 && "$VERSION_CODENAME" == noble ]] ||
    fail "Expected Ubuntu 24.04 (noble). Found $PRETTY_NAME. No packages changed."
[[ -z "${ROS_DISTRO:-}" || "$ROS_DISTRO" == jazzy ]] || fail "Open a clean shell without other ROS distributions."
export LANG=C.UTF-8 LC_ALL=C.UTF-8
cd "$HOME"
installed() {
    [[ "$(dpkg-query -W -f='${Status}' "$1" 2>/dev/null)" == "install ok installed" ]]
}
if [[ "$mode" == install ]]; then
    [[ $EUID -ne 0 ]] || fail "Run as your normal Ubuntu user with sudo access."
    sudo apt-get update
    sudo apt-get install --no-remove -y ca-certificates curl software-properties-common
    sudo add-apt-repository -y universe
    if ! installed ros2-apt-source; then
        repo=https://github.com/ros-infrastructure/ros-apt-source/releases
        tmp=$(mktemp -d)
        trap 'rm -f -- "$tmp/source.deb"; rmdir -- "$tmp"' EXIT
        fetch=(curl --proto '=https' --proto-redir '=https' --retry 3 -fsSL)
        release=$("${fetch[@]}" -o /dev/null -w '%{url_effective}' "$repo/latest")
        tag=${release##*/}
        [[ "$tag" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "Cannot determine the official ROS apt source version."
        "${fetch[@]}" -o "$tmp/source.deb" "$repo/download/$tag/ros2-apt-source_${tag}.noble_all.deb"
        [[ "$(dpkg-deb -f "$tmp/source.deb" Package)" == ros2-apt-source ]] || fail "Unexpected ROS apt source package."
        sudo dpkg -i "$tmp/source.deb"
    fi
    sudo apt-get update
    if [[ -r /etc/apt/sources.list.d/ubuntu.sources ]]; then
        for suite in noble-updates noble-backports; do
            if ! grep -Eq "^Suites:.*[[:space:]]$suite([[:space:]]|$)" /etc/apt/sources.list.d/ubuntu.sources; then
                echo "NOTE  Check Ubuntu apt sources for $suite if ros-dev-tools has dependency errors." >&2
            fi
        done
    fi
    printf 'Installing the %s profile inside %s. Review the apt disk estimate before accepting.\n' "$profile" "$PRETTY_NAME"
    sudo apt-get install --no-remove "${packages[@]}"
fi

missing=0
for pkg in "${packages[@]}"; do
    if installed "$pkg"; then
        dpkg-query -W -f='OK    ${Package}  ${Version}\n' "$pkg"
    else
        printf 'MISS  %s\n' "$pkg"
        missing=1
    fi
done
[[ $missing == 0 ]] || fail "Some packages are missing. Review the list above."
source /opt/ros/jazzy/setup.bash
[[ "$ROS_DISTRO" == jazzy && "$ROS_VERSION" == 2 ]] || fail "Expected ROS 2 Jazzy"
for tool in ros2 gz colcon cmake g++; do
    command -v "$tool" || fail "Missing tool $tool"
done
for pkg in "${ros_packages[@]}"; do
    ros2 pkg prefix "$pkg" >/dev/null || fail "Cannot resolve $pkg"
done
ros2 pkg executables nav2_collision_monitor | grep -E '^nav2_collision_monitor collision_monitor$' ||
    fail "Collision Monitor executable missing"
versions=$(gz sim --versions)
printf 'Gazebo Sim  %s\n' "$versions"
grep -Eq '(^|[^[:digit:]])8\.[0-9]+' <<< "$versions" || fail "Expected Gazebo Sim 8 (Harmonic)"
/usr/bin/python3 - <<'PY'
import sys
import rclpy
from nav2_msgs.msg import CollisionMonitorState
from sensor_msgs.msg import LaserScan
from rosgraph_msgs.msg import Clock
from geometry_msgs.msg import Twist
assert sys.version_info[:2] == (3, 12)
print("Python", sys.version.split()[0], "ROS message imports OK")
PY
printf 'Verified profile %s\n' "$profile"
echo 'NT-014-C3 ENVIRONMENT PASS'
