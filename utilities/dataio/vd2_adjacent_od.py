"""Accumulate adjacent-pair corrections during the ordered brightness scan."""

import json

from .vd2_photodiode import BASIC, MODE, BandOD, adjacent_pairs, reference_region
from .vd2_spectral_od import MATCH_WINDOW

_MAX_PENDING_BYTES = 8 * 1024 * 1024


class AdjacentOD:
    """Hold only reduced BASE spectra until the corresponding ABS is read.

    The brightness scan looks ahead by MATCH_WINDOW pairs. The brightness
    match itself is unrelated to the two consecutive flashes used here.
    """

    def __init__(self, handle, indices, noise):
        self.reference = reference_region(handle)
        self._partners = {ib: ia for ia, ib in adjacent_pairs(handle, indices)}
        self._pending = {}
        self._completed = 0
        self._bands = {}
        self._errors = {}
        machine = json.loads(handle["metadata"].attrs.get("machine_before", "{}"))
        for mode in (BASIC, MODE):
            try:
                self._bands[mode] = BandOD(
                    handle, machine, self.reference, mode == MODE, background=noise
                )
            except ValueError as exc:
                # A bad scope trace must leave the spectral-only output available.
                self._errors[mode] = str(exc)

    def fits_window(self):
        per_pair = sum(band.total_b.nbytes for band in self._bands.values())
        return (
            per_pair * min(len(self._partners), MATCH_WINDOW + 1) <= _MAX_PENDING_BYTES
        )

    def add_base(self, index, frame):
        partner = self._partners.get(index)
        if partner is None:
            return
        spectra = {}
        for mode, band in self._bands.items():
            if mode not in self._errors:
                try:
                    spectra[mode] = band.spectrum(frame)
                except ValueError as exc:
                    self._errors[mode] = str(exc)
        self._pending[partner] = index, spectra

    def add_abs(self, index, frame):
        pair = self._pending.pop(index, None)
        if pair is None:
            return
        ib, spectra = pair
        self._completed += 1
        for mode, base in spectra.items():
            if mode not in self._errors:
                band = self._bands[mode]
                try:
                    band.accumulate(index, ib, band.spectrum(frame), base)
                except ValueError as exc:
                    self._errors[mode] = str(exc)

    def results(self):
        if self._pending or self._completed != len(self._partners):
            raise ValueError("Incomplete paired camera scan")
        for mode, band in self._bands.items():
            if mode not in self._errors:
                try:
                    result = band.result(self._completed)
                except ValueError as exc:
                    self._errors[mode] = str(exc)
                else:
                    yield mode, result
        for mode, message in self._errors.items():
            yield mode, ValueError(message)
