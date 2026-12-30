"""Brightness lookup for the VD2 pre-pulse reference window."""

from collections import OrderedDict

import numpy as np
from scipy.ndimage import gaussian_filter1d


class ReferenceWindow:
    def __init__(self, noise, window, column_window):
        start, stop = window
        if noise.ndim != 2 or not 0 <= start < stop < noise.shape[1]:
            raise ValueError("The reference window must end before the last time row")
        self.region = (
            slice(*column_window) if column_window else slice(None),
            slice(start, stop),
        )
        self.shape = noise.shape
        self.dark = noise[self.region]

    def spectrum(self, image):
        if image.shape != self.shape:
            raise ValueError("ABS, BASE and BRUIT frame shapes do not match")
        return (image[self.region] - self.dark).sum(axis=1)


class BaseMatches:
    """Keep scalar brightness for each BASE and smooth only the selected spectra."""

    MAX_BYTES = 8 * 1024 * 1024
    MAX_FRAMES = 8

    def __init__(self, frames, reference, radius, observe=None):
        indices, self.read = frames
        self.reference = reference
        self.radius = radius
        self.cache = OrderedDict()
        self.cost = 0
        active, brightness = [], []
        for index in indices:
            frame = self.read(index)
            if observe is not None:
                observe(frame)
            level = reference.spectrum(frame).sum()
            if np.isfinite(level) and level > 0:
                active.append(index)
                brightness.append(level)
                # Retain short series only when the entire set fits.
                if (
                    len(indices) <= self.MAX_FRAMES
                    and frame.nbytes * len(indices) <= self.MAX_BYTES
                ):
                    self._retain(index, frame, None)
        if not active:
            raise ValueError(
                "BASE has no positive intensity in the selected reference window"
            )
        self.indices = np.asarray(active, dtype=int)
        self.brightness = np.log(brightness)
        if radius is None:
            order = np.argsort(self.brightness, kind="stable")
            self.brightness = self.brightness[order]
            self.indices = self.indices[order]

    def closest(self, index, intensity):
        target = np.log(intensity)
        if self.radius is None:
            insertion = np.searchsorted(self.brightness, target)
            start, stop = max(0, insertion - 1), insertion + 1
        else:
            start, stop = np.searchsorted(
                self.indices, (index - self.radius, index + self.radius + 1)
            )
        candidates = self.indices[start:stop]
        if not len(candidates):
            return None
        order = np.lexsort(
            (np.abs(candidates - index), np.abs(self.brightness[start:stop] - target))
        )
        return candidates[order[0]]

    def _retain(self, index, frame, spectrum):
        if frame.nbytes > self.MAX_BYTES:
            return
        while self.cache and (
            len(self.cache) >= self.MAX_FRAMES
            or self.cost + frame.nbytes > self.MAX_BYTES
        ):
            _, (old, _) = self.cache.popitem(last=False)
            self.cost -= old.nbytes
        self.cache[index] = (frame, spectrum)
        self.cost += frame.nbytes

    def selected(self, index):
        entry = self.cache.get(index)
        if entry is not None:
            self.cache.move_to_end(index)
            frame, smoothed = entry
            if smoothed is not None:
                return entry
        else:
            frame = self.read(index)
        smoothed = gaussian_filter1d(self.reference.spectrum(frame), 5, mode="nearest")
        if entry is None:
            self._retain(index, frame, smoothed)
        else:
            self.cache[index] = (frame, smoothed)
        return frame, smoothed
