"""Simulation fixture. Input timestamps come from the sensor clock."""


class ScanAdapter:
    def forward(self, batch, acquired_ns):
        return acquired_ns
