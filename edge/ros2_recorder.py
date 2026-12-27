"""ROS 2 adapter. Loaded only by the explicitly started Linux worker."""

import os
import time
from contextlib import ExitStack

from edge import collector_guard as guard
from edge import ros2_probe
from edge.quality import Subscription


def topic_metadata(bag, item, index, distro):
    fields = {"name": item["topic"], "type": item["message_type"], "serialization_format": "cdr"}
    if distro == "jazzy":
        fields["id"] = index
    return bag.TopicMetadata(**fields)


def subscription_qos(qos, request):
    return qos.QoSProfile(
        depth=request["depth"],
        reliability=getattr(qos.ReliabilityPolicy, request["reliability"]),
        durability=getattr(qos.DurabilityPolicy, request["durability"]),
    )


def loss_options(distro, observation):
    """Install optional loss telemetry without retrying subscription creation."""
    try:
        if distro == "humble":
            from rclpy.qos_event import SubscriptionEventCallbacks, UnsupportedEventTypeError
        else:
            from rclpy.event_handler import SubscriptionEventCallbacks, UnsupportedEventTypeError
    except ImportError:
        return {}

    class LossCallbacks(SubscriptionEventCallbacks):
        def create_event_handlers(self, *args, **kwargs):
            try:
                handlers = super().create_event_handlers(*args, **kwargs)
            except UnsupportedEventTypeError:
                self.message_lost = None
                return super().create_event_handlers(*args, **kwargs)
            observation.lost = 0
            return handlers

    return {"event_callbacks": LossCallbacks(message_lost=observation.message_lost)}


class RosRecorder:
    def __init__(self, session, policy):
        self.session = session
        self.task = session.task
        self.policy = policy
        self.topics = [item["topic"] for item in self.task["channels"]]
        self.distro = os.environ.get("ROS_DISTRO")
        self.stack = ExitStack()
        self.callback_failed = False

    def _admit(self):
        graph = {
            "schema_version": "driver-snapshot/v1",
            "device_id": self.task["device_id"],
            "observed_unix_s": int(time.time()),
            "domain_id": self.node.context.get_domain_id(),
            "ros_version": os.environ.get("ROS_VERSION"),
            "ros_distro": self.distro,
            "graph_status": "observed",
            "mcap_writer": self.writer_available,
            "packages": None,
            "topics": ros2_probe.discover(self.node, self.topics),
        }
        check = guard.assess(
            self.task, self.policy, graph, self.session.status["task_sha256"], int(time.time())
        )
        guard.require(
            check["status"] == "eligible",
            check["notes"][0] if check["notes"] else "review_required",
        )
        return graph

    def __enter__(self):
        guard.require(
            self.distro in ("humble", "jazzy")
            and self.distro in self.policy["distributions"]
            and os.environ.get("ROS_VERSION") == "2",
            "ros_environment",
        )
        guard.require(
            os.environ.get("ROS_DOMAIN_ID", "0") == str(self.task["domain_id"]), "domain_mismatch"
        )
        import rclpy
        import rosbag2_py as bag
        from rclpy import qos
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.signals import SignalHandlerOptions
        from rosidl_runtime_py.utilities import get_message

        self.writer_available = "mcap" in bag.get_registered_writers()
        guard.require(self.writer_available, "writer_unverified")
        try:
            rclpy.init(
                args=[],
                domain_id=self.task["domain_id"],
                signal_handler_options=SignalHandlerOptions.NO,
            )
            self.stack.callback(rclpy.shutdown)
            self.node = rclpy.create_node(
                "nav2_triage_recorder_" + str(os.getpid()),
                use_global_arguments=False,
                enable_rosout=False,
                start_parameter_services=False,
            )
            self.stack.callback(self.node.destroy_node)
            self.executor = SingleThreadedExecutor()
            self.stack.callback(self.executor.shutdown)
            self.executor.add_node(self.node)
            time.sleep(2)
            graph = self._admit()
            self.session.status["graph_sha256"] = guard.digest(graph)
            self.session.status["ros_distro"] = self.distro
            self.writer = bag.SequentialWriter()
            guard.require(callable(getattr(self.writer, "close", None)), "writer_close_unsupported")
            self.bag = bag
            self.opened = False
            if not self.session.window:
                self._open_writer()
            for item in self.task["channels"]:
                topic = item["topic"]
                message_class = get_message(item["message_type"])
                observation = Subscription(graph["topics"][topic])
                self.session.quality.channels[topic].subscription = observation
                subscription = self.node.create_subscription(
                    message_class,
                    topic,
                    self._callback(topic),
                    subscription_qos(qos, observation.request),
                    raw=True,
                    **loss_options(self.distro, observation),
                )
                guard.require(subscription.topic_name == topic, "unexpected_remapping")
            return self
        except BaseException:
            self.stack.close()
            raise

    def _open_writer(self):
        self.writer.open(
            self.bag.StorageOptions(uri=str(self.session.folder / "bag"), storage_id="mcap"),
            self.bag.ConverterOptions("cdr", "cdr"),
        )
        self.stack.callback(self.writer.close)
        for index, item in enumerate(self.task["channels"], start=1):
            self.writer.create_topic(topic_metadata(self.bag, item, index, self.distro))
        self.opened = True

    def _write(self, topic, data, stamp):
        if not self.opened:
            self._open_writer()
        self.writer.write(topic, data, stamp)

    def _callback(self, topic):
        def consume(data):
            try:
                self.session.accept(topic, data, time.time_ns(), self._write)
            except Exception:
                self.callback_failed = True
                raise

        return consume

    def pump(self, session):
        next_check = time.monotonic() + 2
        while session.active():
            if time.monotonic() >= next_check:
                try:
                    graph = self._admit()
                    for topic in self.topics:
                        session.quality.channels[topic].subscription.refresh(graph["topics"][topic])
                except guard.Denied as exc:
                    if str(exc).startswith(("no_publisher:", "unobserved:")):
                        session.disconnect(str(exc))
                    else:
                        session.stop(str(exc))
                    break
                except (RuntimeError, OSError):
                    session.disconnect("graph_unavailable")
                    break
                next_check = time.monotonic() + 2
            try:
                self.executor.spin_once(timeout_sec=0.1)
            except (RuntimeError, OSError):
                if self.callback_failed:
                    raise
                session.disconnect("executor_interrupted")
                break

    def __exit__(self, *exc):
        self.stack.close()
