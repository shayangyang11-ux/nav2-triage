"""Headless Gazebo Harmonic clock and a velocity-driven rigid body."""

from pathlib import Path

from gz.math7 import Vector3d
from gz.sim8 import Link, Model, TestFixture, World, world_entity

MS = 1_000_000


class Platform:
    def __init__(self):
        self.time = 0
        self.speed = 0.0
        self.x = None
        self.link = None
        self.fixture = TestFixture(str(Path(__file__).with_name("world.sdf")))
        self.fixture.on_pre_update(self.before)
        self.fixture.on_post_update(self.after)
        self.fixture.finalize()
        self.server = self.fixture.server()

    def before(self, info, ecm):
        if self.link is None:
            world = World(world_entity(ecm))
            model = Model(world.model_by_name(ecm, "platform"))
            self.link = Link(model.link_by_name(ecm, "base_link"))
        self.link.set_linear_velocity(ecm, Vector3d(self.speed, 0, 0))

    def after(self, info, ecm):
        self.time = round(info.sim_time.total_seconds() * 1e9)
        self.x = self.link.world_pose(ecm).pos().x()

    def advance(self, target):
        delta = target - self.time
        if delta < 0 or delta % MS:
            raise ValueError("Expected monotone millisecond steps")
        if delta:
            self.server.run(True, delta // MS, False)
        if self.time != target or self.x is None:
            raise RuntimeError("Gazebo did not reach requested time")
        return self.x
