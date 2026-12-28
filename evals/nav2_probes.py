# ruff: noqa: RUF001  # Chinese report typography
"""Post-scoring counterexamples. Hand-written arithmetic, never run upstream code."""


def rotation():
    # Compare the slower candidate to the initial command, velocities in tenths.
    return [
        dict(
            slow=slow,
            command=fast,
            planar_only=sum(x * x for x in slow[:2]) < sum(x * x for x in fast[:2]),
            including_yaw=sum(x * x for x in slow) < sum(x * x for x in fast),
        )
        for slow, fast in [([0, 0, 5], [0, 0, 10]), ([5, 0, 0], [10, 0, 0])]
    ]


def threshold():
    # Disambiguate the strict comparison and an overridden threshold by reading it back.
    return [
        dict(points=n, strict=n > 4, inclusive=n >= 4, legacy_override_inclusive=n >= 5)
        for n in (3, 4, 5)
    ]


def height():
    # Pure translation, no rotation. Hold obstacle height in the base frame fixed.
    return [
        dict(
            mount_mm=offset,
            raw_z_mm=600 - offset,
            base_z_mm=600,
            raw_in_band=400 <= 600 - offset <= 800,
            base_in_band=400 <= 600 <= 800,
        )
        for offset in (0, 500)
    ]


def illustrate(revision):
    if revision == "42d0bbd026f84fb6447982f4448ea5c51f6fdebb":
        note = "仅改变角速度时，平面速度平方和相等。再用纯直行对照，两种比较均能区分。仍需确认运行路径是否调用该比较。"
        rows = rotation()
    elif revision == "f3a041a7d7081ab35d6c4fcd208d0949829a77e1":
        note = "点数 3、4、5 不能区分严格大于 4 和大于等于 5。先读回实际阈值并排除旧参数覆盖，再核对检测状态的比较符。"
        rows = threshold()
    elif revision == "94062abd3ade251fe61b69deec069336368773db":
        note = "固定基座系障碍物高度 600 mm，筛选区间 400–800 mm。传感器升高 500 mm 时，原始 z 应同步减少 500 mm。只改 TF、保持点云不变会移动障碍物，无法验证这个症状。"
        rows = height()
    else:
        raise ValueError("Unknown historical case")
    return dict(kind="manual_arithmetic", note=note, rows=rows)
