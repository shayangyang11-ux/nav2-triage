"""Fixed stimuli. Must be PID 1 in a new namespace with loopback as its only NIC."""

import json
import os
import signal
import socket
import subprocess
import time
from contextlib import ExitStack
from pathlib import Path

import rclpy
from fixture import CHANGES, REPEATS
from geometry_msgs.msg import Twist, TwistStamped
from lifecycle_msgs.msg import Transition
from lifecycle_msgs.srv import ChangeState, GetState
from rclpy.context import Context
from rclpy.executors import SingleThreadedExecutor

TYPES = {"Twist": Twist, "TwistStamped": TwistStamped}


def stop(child):
    if child.poll() is not None:
        raise RuntimeError("Unexpected smoother exit")
    child.send_signal(signal.SIGINT)
    child.wait(timeout=4)


def lifecycle(node, namespace, activate):
    def service(kind, name, request):
        cli = node.create_client(kind, f"{namespace}/velocity_smoother/{name}")
        if not cli.wait_for_service(timeout_sec=4):
            raise TimeoutError(name)
        result = cli.call_async(request)
        rclpy.spin_until_future_complete(node, result, timeout_sec=4)
        if not result.done():
            raise TimeoutError(name)
        return result.result()

    steps = [Transition.TRANSITION_CONFIGURE]
    if activate:
        steps.append(Transition.TRANSITION_ACTIVATE)
    for step in steps:
        req = ChangeState.Request(transition=Transition(id=step))
        if not service(ChangeState, "change_state", req).success:
            raise RuntimeError("Lifecycle transition failed")
    return service(GetState, "get_state", GetState.Request()).current_state.label


def endpoint(query, node, ns):
    entries = [
        (name.rsplit("/", 1)[1], t.rsplit("/", 1)[1])
        for name, types in query(node, ns)
        for t in types
        if t in ("geometry_msgs/msg/Twist", "geometry_msgs/msg/TwistStamped")
    ]
    if len(entries) != 1:
        raise RuntimeError(f"Ambiguous graph: {node} {entries}")
    return entries[0]


def trial(arm, rep):
    ns = f"/lab{rep}{arm}"
    config = {
        k: json.loads(Path(arm, f"{k}.json").read_bytes())
        for k in ("controller", "smoother", "driver", "supervisor")
    }
    src, mid, dst = config["controller"], config["smoother"], config["driver"]
    cmd = [
        "/opt/ros/jazzy/lib/nav2_velocity_smoother/velocity_smoother",
        "--ros-args",
        "-r",
        f"__ns:={ns}",
        "-r",
        "cmd_vel:=" + mid["input"],
        "-r",
        "cmd_vel_smoothed:=" + mid["output"],
        "-p",
        "enable_stamped_cmd_vel:=true",
        "-p",
        "feedback:=OPEN_LOOP",
    ]
    with ExitStack() as stack:
        rclpy.init()
        stack.callback(rclpy.shutdown)

        def make(name):
            node = rclpy.create_node(name, namespace=ns)
            stack.callback(node.destroy_node)
            return node

        source = make("controller")
        # Driver and probe can disagree on the type of one topic. Use separate participants.
        ctx = Context()
        ctx.init()
        stack.callback(ctx.shutdown)
        driver = rclpy.create_node("driver", namespace=ns, context=ctx)
        stack.callback(driver.destroy_node)
        executor = SingleThreadedExecutor(context=ctx)
        stack.callback(executor.shutdown)
        executor.add_node(driver)
        observer = make("observer")
        pub = source.create_publisher(TYPES[src["type"]], src["output"], 10)
        received = []
        filtered = []

        def observe(target):
            def callback(msg):
                body = msg.twist if isinstance(msg, TwistStamped) else msg
                if body.linear.x > 0:
                    target.append(body.linear.x)

            return callback

        sink = driver.create_subscription(TYPES[dst["type"]], dst["input"], observe(received), 20)
        tap = observer.create_subscription(TwistStamped, mid["output"], observe(filtered), 20)
        child = subprocess.Popen(cmd)
        stack.callback(stop, child)
        state = lifecycle(observer, ns, config["supervisor"]["activate"])

        def pump(seconds):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                rclpy.spin_once(observer, timeout_sec=0.005)
                executor.spin_once(timeout_sec=0.005)

        pump(0.45)
        if tap.get_publisher_count() != 1:
            raise RuntimeError("Monitor not matched")
        publishers = observer.get_publisher_names_and_types_by_node
        subscribers = observer.get_subscriber_names_and_types_by_node
        graph = {
            "controller": endpoint(publishers, "controller", ns),
            "input": endpoint(subscribers, "velocity_smoother", ns),
            "output": endpoint(publishers, "velocity_smoother", ns),
            "driver": endpoint(subscribers, "driver", ns),
        }

        def matches():
            return [pub.get_subscription_count(), sink.get_publisher_count()]

        before = matches()
        sent = 0
        for _ in range(10):
            if src["enabled"]:
                msg = TYPES[src["type"]]()
                if isinstance(msg, TwistStamped):
                    msg.header.stamp = source.get_clock().now().to_msg()
                    msg.twist.linear.x = 0.15
                else:
                    msg.linear.x = 0.15
                pub.publish(msg)
                sent += 1
            pump(0.05)
        pump(0.2)
        if before != matches() or tap.get_publisher_count() != 1:
            raise RuntimeError("Unstable endpoints")
        return dict(
            files=config,
            graph=graph,
            state=state,
            matched=before,
            traffic=dict(sent=sent, filtered=len(filtered), received=len(received)),
        )


if __name__ == "__main__":
    if os.getpid() != 1 or {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise RuntimeError("Expected private PID and network namespaces")
    for rep in range(REPEATS):
        for arm in CHANGES:
            data = trial(arm, rep)
            Path(f"{arm}{rep}.json").write_text(json.dumps(data))
            print(rep, arm, data["traffic"], data["state"], data["matched"])
