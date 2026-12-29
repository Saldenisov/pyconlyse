"""Source snapshots for the selection plot. Cursor reductions stay request-local."""

import numpy as np
from treatment_h5_conversion import _file_revision, h5py
from treatment_read_cache import SessionReadCache, stable_source
from treatment_spectral_od import paired_frames


def check_index(index, count):
    if index < 0 or index >= int(count):
        raise ValueError("Selected map index is outside the available range")


class SelectionFrameCache(SessionReadCache):
    def read(self, session, path, opener, index, first_abs):
        try:
            revision = _file_revision(path)
            key = path.absolute(), revision, index, first_abs

            def load():
                with h5py.File(path, "r") as handle:
                    info = opener.critical_info_from_handle(handle, path)
                    check_index(index, info.number_maps)
                    reusable = stable_source(handle, "beam_on", "map_selection")
                    is_abs = False
                    if first_abs is not None:
                        abs_ids, _ = paired_frames(np.array([index]), handle, first_abs)
                        is_abs = bool(len(abs_ids))
                    raw = handle[opener._data_key(handle)][index]
                    data = np.asarray(opener._reorient_data2d(raw, info), dtype=float)
                if revision != _file_revision(path):
                    raise ValueError("H5 source changed while reading the selected map")
                arrays = (data, info.wavelengths, info.timedelays)
                for array in arrays:
                    array.setflags(write=False)
                cost = sum(a.nbytes for a in arrays) + 1024
                return (info, data, is_abs), cost if reusable else 0

            if not session:
                return load()[0]
            return self.get(session, key, load)
        except (OSError, KeyError) as exc:
            raise ValueError(f"Could not read selected H5 map from '{path}'") from exc
