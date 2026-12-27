"""Reconcile a pinned deployment snapshot with observed topics and the monitor event."""

from nav2_triage.domain.evidence import Monitor, Preflight
from nav2_triage.domain.incident import Role
from nav2_triage.domain.parameters import ConfigIssue, ConfigurationReview


def review_parameters(report: Preflight, monitor: Monitor | None) -> ConfigurationReview | None:
    snapshot, deployment = report.parameters, report.deployment
    if not snapshot or not deployment:
        return None
    params = snapshot.settings
    if params is None:
        reasons = tuple(ConfigIssue(code="parameter_missing", setting=k) for k in snapshot.missing)
        return ConfigurationReview(
            status="missing",
            selected_source=None,
            timeout_ns=None,
            stop_zones=(),
            active_sources=(),
            timeout_sources=(),
            issues=reasons
            or (
                ConfigIssue(
                    code="node_missing" if snapshot.sha256 else "snapshot_missing",
                    setting=snapshot.binding.node,
                ),
            ),
        )

    topics = {b.role: b.topic for b in report.bindings}
    issues: list[ConfigIssue] = []
    for key, role, actual in (
        ("state_topic", Role.MONITOR, params.state_topic),
        ("cmd_vel_in_topic", deployment.control_chain[-3], params.input_topic),
        ("cmd_vel_out_topic", Role.OUTPUT, params.output_topic),
    ):
        if topics[role] and topics[role] != actual:
            issues.append(
                ConfigIssue(
                    code="topic_mismatch", setting=key, expected=topics[role], actual=actual
                )
            )
    spec = deployment.investigation
    if spec and params.base_frame != spec.target_frame:
        issues.append(
            ConfigIssue(
                code="frame_mismatch",
                setting="base_frame_id",
                expected=spec.target_frame,
                actual=params.base_frame,
            )
        )

    active = tuple(s.name for s in params.sources if s.enabled)
    eligible = tuple(s.name for s in params.sources if s.enabled and s.timeout_ns != "0")
    matched = [
        s for s in params.sources if s.kind == "scan" and s.topic == topics[Role.OBSERVATION]
    ]
    enabled = [s for s in matched if s.enabled]
    selected = enabled[0] if len(enabled) == 1 else None
    if not selected:
        issues.append(
            ConfigIssue(
                code="source_ambiguous"
                if enabled
                else "source_disabled"
                if matched
                else "source_unmapped",
                setting="observation_sources",
                expected=topics[Role.OBSERVATION],
                actual=", ".join(s.name for s in matched) or None,
            )
        )
    elif (
        deployment.source_timeout_ns is not None
        and selected.timeout_ns != deployment.source_timeout_ns
    ):
        issues.append(
            ConfigIssue(
                code="timeout_mismatch",
                setting=selected.name + ".source_timeout",
                expected=deployment.source_timeout_ns,
                actual=selected.timeout_ns,
            )
        )

    stops = tuple(z.name for z in params.zones if z.enabled and z.action == "stop")
    if deployment.stop_polygons and set(deployment.stop_polygons) != set(stops):
        issues.append(
            ConfigIssue(
                code="zones_mismatch",
                setting="polygons",
                expected=", ".join(deployment.stop_polygons),
                actual=", ".join(stops),
            )
        )
    if monitor and monitor.action_type == 1:
        name = monitor.polygon_name
        if name == "invalid source":
            if not eligible:
                issues.append(ConfigIssue(code="no_timeout_source", setting="source_timeout"))
            elif selected and selected.name not in eligible:
                issues.append(
                    ConfigIssue(
                        code="source_not_responsible", setting=selected.name + ".source_timeout"
                    )
                )
            elif len(eligible) > 1:
                issues.append(
                    ConfigIssue(
                        code="multiple_sources",
                        setting="observation_sources",
                        actual=", ".join(eligible),
                    )
                )
        else:
            zone = next((z for z in params.zones if z.name == name), None)
            if zone is None:
                issues.append(ConfigIssue(code="zone_unknown", setting="polygons", expected=name))
            elif not zone.enabled:
                issues.append(
                    ConfigIssue(
                        code="zone_disabled",
                        setting=name + ".enabled",
                        expected="true",
                        actual="false",
                    )
                )
            elif zone.action != "stop":
                issues.append(
                    ConfigIssue(
                        code="zone_not_stop",
                        setting=name + ".action_type",
                        expected="stop",
                        actual=zone.action,
                    )
                )

    conflict = any(i.code not in ("multiple_sources", "source_not_responsible") for i in issues)
    if monitor is None:
        issues.append(ConfigIssue(code="event_unavailable", setting="state_topic"))
    return ConfigurationReview(
        status="conflict" if conflict else "limited" if issues else "consistent",
        selected_source=selected.name if selected else None,
        timeout_ns=selected.timeout_ns if selected else None,
        stop_zones=stops,
        active_sources=active,
        timeout_sources=eligible,
        issues=tuple(issues),
    )


def effective_timeout(report: Preflight, review: ConfigurationReview | None) -> str | None:
    if review:
        return review.timeout_ns if review.status in ("consistent", "limited") else None
    return report.deployment.source_timeout_ns if report.deployment else None


def stop_zones(report: Preflight, review: ConfigurationReview | None) -> tuple[str, ...]:
    if review:
        return review.stop_zones if review.status == "consistent" else ()
    return report.deployment.stop_polygons if report.deployment else ()
