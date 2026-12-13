"""Lightweight worker entry points for the Windows spawn tests."""

import os


def _worker_process_id(_data_type, _progress_queue):
    return os.getpid()


def _overlapping_worker_process_id(_data_type, peer, started, _progress_queue):
    if started is not None:
        with started:
            started.send(True)
    with peer:
        peer.send(True)
        assert peer.poll(15), "The second CPU worker did not reach the rendezvous"
        peer.recv()
    return os.getpid()
