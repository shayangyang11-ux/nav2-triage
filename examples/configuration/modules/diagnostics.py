def select(packet, history):
    return history.setdefault(packet.header.frame_id, packet.header.stamp)
