"""SE(3) operations on right-handed, metre-based poses. Quaternions use xyzw."""

import math

from nav2_triage.domain.transforms import Pose, Quaternion, Vector

IDENTITY = Pose(translation=(0.0, 0.0, 0.0), rotation_xyzw=(0.0, 0.0, 0.0, 1.0))


def _unit(q: Quaternion) -> Quaternion:
    n = math.hypot(*q)
    x, y, z, w = q
    return x / n, y / n, z / n, w / n


def _mul(a: Quaternion, b: Quaternion) -> Quaternion:
    x, y, z, w = a
    i, j, k, scalar = b
    return (
        w * i + x * scalar + y * k - z * j,
        w * j - x * k + y * scalar + z * i,
        w * k + x * j - y * i + z * scalar,
        w * scalar - x * i - y * j - z * k,
    )


def _rotate(q: Quaternion, v: Vector) -> Vector:
    x, y, z, w = q
    a, b, c, _ = _mul(_mul(q, (*v, 0.0)), (-x, -y, -z, w))
    return a, b, c


def compose(outer: Pose, inner: Pose) -> Pose:
    q = _unit(outer.rotation_xyzw)
    x, y, z = outer.translation
    i, j, k = _rotate(q, inner.translation)
    return Pose(
        translation=(x + i, y + j, z + k), rotation_xyzw=_unit(_mul(q, inner.rotation_xyzw))
    )


def inverse(p: Pose) -> Pose:
    x, y, z, w = _unit(p.rotation_xyzw)
    a, b, c = p.translation
    q = (-x, -y, -z, w)
    return Pose(translation=_rotate(q, (-a, -b, -c)), rotation_xyzw=q)


def interpolate(a: Pose, b: Pose, t: float) -> Pose:
    if not 0 <= t <= 1:
        raise ValueError("Extrapolation not permitted")
    q, r = _unit(a.rotation_xyzw), _unit(b.rotation_xyzw)
    dot = math.sumprod(q, r)
    # The two quaternion signs describe the same orientation. Use the short arc.
    u, v = 1 - t, t
    if abs(dot) < 1 - 1e-10:
        angle = math.acos(abs(dot))
        u, v = math.sin((1 - t) * angle) / math.sin(angle), math.sin(t * angle) / math.sin(angle)
    if dot < 0:
        v = -v
    rot = [u * i + v * j for i, j in zip(q, r, strict=True)]
    pos = [x + (y - x) * t for x, y in zip(a.translation, b.translation, strict=True)]
    return Pose(
        translation=(pos[0], pos[1], pos[2]), rotation_xyzw=_unit((rot[0], rot[1], rot[2], rot[3]))
    )
