"""Bind only unambiguous deployment topics. Never infer names from suffixes."""

from collections import Counter, defaultdict

from nav2_triage.domain.control_chain import COMMAND_ROLES
from nav2_triage.domain.evidence import Binding, MappingStatus, WindowScan
from nav2_triage.domain.incident import ChannelReport, Manifest, Role
from nav2_triage.domain.motion import ODOMETRY, TWIST_TYPES


def _status(
    role: Role,
    topic: str | None,
    channels: list[ChannelReport],
    shared: bool,
    commands: tuple[str, ...],
) -> MappingStatus:
    if topic is None:
        return "unmapped"
    if shared:
        return "shared_topic"
    if not channels:
        return "absent"
    if len(channels) != 1:
        return "ambiguous"
    name = channels[0].message_type
    if role in COMMAND_ROLES and name not in commands:
        return "wrong_type"
    if role == Role.ODOMETRY and name != ODOMETRY:
        return "wrong_type"
    if role == Role.ROSOUT and name != "rcl_interfaces/msg/Log":
        return "wrong_type"
    if role in (Role.TF, Role.TF_STATIC) and name != "tf2_msgs/msg/TFMessage":
        return "wrong_type"
    return "resolved"


def resolve_roles(manifest: Manifest, scan: WindowScan) -> tuple[Binding, ...]:
    by_topic: dict[str, list[ChannelReport]] = defaultdict(list)
    for channel in scan.inspection.channels:
        by_topic[channel.topic].append(channel)
    usage = Counter(manifest.topics.values())
    counts = Counter(s.channel_id for s in scan.samples)
    bindings: list[Binding] = []
    motion = manifest.deployment.motion if manifest.deployment else None
    commands = motion.command_types if motion else TWIST_TYPES
    for role in manifest.active_roles:
        topic = manifest.topics.get(role)
        choices = by_topic[topic] if topic else []
        status = _status(role, topic, choices, bool(topic and usage[topic] > 1), commands)
        chosen = choices[0] if status == "resolved" else None
        bindings.append(
            Binding(
                role=role,
                topic=topic,
                status=status,
                candidates=tuple(c.channel_id for c in choices),
                channel_id=chosen.channel_id if chosen else None,
                clock=manifest.clock_for(role),
                history_count=counts[chosen.channel_id] - chosen.window.message_count
                if chosen
                else 0,
                event_count=chosen.window.message_count if chosen else 0,
            )
        )
    return tuple(bindings)
