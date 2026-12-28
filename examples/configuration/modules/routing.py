from sensor.clock import select as origin


def acquire(sample, history):
    return origin(sample, history)
