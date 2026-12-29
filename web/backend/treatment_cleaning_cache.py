"""Short-lived H5 cleaning profiles, isolated by session and source revision."""

import numpy as np
from treatment_cleaning_h5 import read_h5_traces
from treatment_h5_conversion import _file_revision, h5py
from treatment_read_cache import SessionReadCache, stable_source


def _key(path, info):
    return (
        path.absolute(),
        _file_revision(path),
        info.number_maps,
        np.asarray(info.wavelengths).tobytes(),
        np.asarray(info.timedelays).tobytes(),
    )


class CleaningProfileCache(SessionReadCache):
    def read(self, session, path, opener, info):
        key = _key(path, info)

        def load():
            with h5py.File(path, "r") as source:
                reusable = stable_source(source)
                values = read_h5_traces(
                    path, opener, info, for_sam=True, handle=source, revision=key[1]
                )
            if _file_revision(path) != key[1]:
                raise ValueError(
                    "H5 source changed while reading the cleaning profiles"
                )
            traces, deleted, profiles = values
            # Include a conservative per-row allowance for the descriptor,
            # array view, fingerprint, list entry and Python scalar objects.
            cost = (
                traces.nbytes + 512 * len(profiles) + len(key[-1]) + len(key[-2]) + 1024
            )
            traces.setflags(write=False)
            for profile in profiles:
                profile.trace.setflags(write=False)
            return (traces, deleted, tuple(profiles)), cost if reusable else 0

        return self.get(session, key, load)
