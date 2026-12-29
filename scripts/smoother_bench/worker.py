"""Jazzy side of the experiment. Only run as PID 1 with a private loopback."""

import json
import os
import signal
import socket
import subprocess
import time
from contextlib import ExitStack
from pathlib import Path

import rclpy
import rosbag2_py
from geometry_msgs.msg import TwistStamped
from lifecycle_msgs.msg import Transition
from lifecycle_msgs.srv import ChangeState
from protocol import ARMS, HZ, INPUT, OPTION, PERIOD_NS, TOPICS, TYPE, digest
from rcl_interfaces.srv import GetParameters, ListParameters
from rclpy.parameter import parameter_value_to_python
from rclpy.serialization import serialize_message

NODE = "/p2g/velocity_smoother/"


def call(node, service, name, request):
    client = node.create_client(service, NODE + name)
    if not client.wait_for_service(timeout_sec=5):
        raise TimeoutError(name)
    future = client.call_async(request)
    rclpy.spin_until_future_complete(node, future, timeout_sec=4)
    if not future.done():
        raise TimeoutError(name)
    return future.result()


def activate(node, expected):
    for action in (Transition.TRANSITION_CONFIGURE, Transition.TRANSITION_ACTIVATE):
        req = ChangeState.Request(transition=Transition(id=action))
        if not call(node, ChangeState, "change_state", req).success:
            raise RuntimeError("Lifecycle transition failed")
    names = ["enable_stamped_cmd_vel", "smoothing_frequency", "feedback", "use_sim_time"]
    declared = call(node, ListParameters, "list_parameters", ListParameters.Request()).result.names
    if OPTION in declared:
        names.append(OPTION)
    values = call(node, GetParameters, "get_parameters", GetParameters.Request(names=names)).values
    params = dict(zip(names, map(parameter_value_to_python, values), strict=True))
    if params.get(OPTION) is not expected or (OPTION in declared) != (expected is not None):
        raise RuntimeError("Unexpected stamp policy")
    return params


def record(node, folder):
    # Observe both topics via subscriptions. No synthetic log times or inferred frames.
    pub = node.create_publisher(TwistStamped, TOPICS["upstream"], 10)
    frames = []

    def observe(topic):
        def capture(msg):
            if len(frames) >= 512:
                raise RuntimeError("Unexpected traffic")
            received = time.time_ns()
            frames.append((topic, serialize_message(msg), received))

        return capture

    for topic in TOPICS.values():
        node.create_subscription(TwistStamped, topic, observe(topic), 32)
    limit = time.monotonic() + 5
    while pub.get_subscription_count() != 2 or node.count_publishers(TOPICS["smoothed"]) != 1:
        if time.monotonic() > limit:
            raise TimeoutError("Topic discovery")
        rclpy.spin_once(node, timeout_sec=0.01)

    def until(deadline):
        while (left := deadline - time.monotonic_ns()) > 0:
            rclpy.spin_once(node, timeout_sec=left / 1e9)

    until(time.monotonic_ns() + 200_000_000)
    start = time.monotonic_ns()
    for index, speed in enumerate(INPUT):
        until(start + index * PERIOD_NS)
        msg = TwistStamped()
        msg.header.frame_id = "base_link"
        msg.twist.linear.x = speed
        msg.header.stamp = node.get_clock().now().to_msg()
        pub.publish(msg)
    until(start + len(INPUT) * PERIOD_NS)
    bag = rosbag2_py.SequentialWriter()
    bag.open(
        rosbag2_py.StorageOptions(uri=str(folder), storage_id="mcap"),
        rosbag2_py.ConverterOptions("cdr", "cdr"),
    )
    try:
        for i, topic in enumerate(TOPICS.values(), 1):
            bag.create_topic(
                rosbag2_py.TopicMetadata(id=i, name=topic, type=TYPE, serialization_format="cdr")
            )
        for row in frames:
            bag.write(*row)
    finally:
        bag.close()


def stop(child):
    child.send_signal(signal.SIGINT)
    try:
        child.wait(timeout=3)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()
        raise


def main():
    if os.getpid() != 1 or {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise RuntimeError("Expected private PID and network namespaces")
    for arm, (version, expected) in ARMS.items():
        binary = Path(version) / "build" / "smoother"
        cmd = [
            binary,
            "--ros-args",
            "-r",
            "__ns:=/p2g",
            "-p",
            "enable_stamped_cmd_vel:=true",
            "-p",
            f"smoothing_frequency:={HZ}",
            "-p",
            "feedback:=OPEN_LOOP",
        ]
        if expected:
            cmd.extend(["-p", OPTION + ":=true"])
        with ExitStack() as stack:
            rclpy.init()
            stack.callback(rclpy.shutdown)
            node = rclpy.create_node("observer_" + arm)
            stack.callback(node.destroy_node)
            child = subprocess.Popen(cmd)
            stack.callback(stop, child)
            params = activate(node, expected)
            record(node, Path(arm))
            if child.poll() is not None:
                raise RuntimeError("Smoother exited early")
        (Path(arm) / "observed.json").write_text(
            json.dumps({"parameters": params, "binary": digest(binary)})
        )


if __name__ == "__main__":
    main()
