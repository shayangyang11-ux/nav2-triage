"""Simulation fixture. Input timestamps come from the sensor clock."""


class ScanAdapter:
    def __init__(self):
        self.batch = None
        self.stamp = None

    def forward(self, batch, acquired_ns):
        if self.batch != batch:
            self.batch = batch
            self.stamp = acquired_ns
        return self.stamp
