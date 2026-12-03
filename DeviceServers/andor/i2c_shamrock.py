"""SR303i I2C access in the Newton SDK owner, with a Tango-only facade.

The 64-bit atshamrock SDK dynamically loads the literal name atmcd32d.dll.
Use one private, version-pinned copy of the installed 64-bit camera SDK for
both libraries. Never load a second camera SDK in the spectrograph server.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
from types import SimpleNamespace
from uuid import uuid4


READ_METHODS = frozenset({
    'get_device_info', 'get_wavelength', 'get_grating', 'get_gratings_number',
    'get_grating_info', 'get_slit_width', 'get_calibration',
})
WRITE_METHODS = frozenset({
    'set_wavelength', 'set_grating', 'set_slit_width',
    'set_number_pixels', 'set_pixel_width', 'goto_zero_order',
})


def prepare_i2c_libraries(sdk_path, shamrock_path, cache_root=None):
    """Stage installed vendor DLLs; no installation directory is modified."""
    sdk = Path(sdk_path)
    if sdk.is_dir():
        sdk = sdk / 'atmcd64d.dll'
    spec = Path(shamrock_path)
    sources = {'atmcd32d.dll': sdk, 'atshamrock.dll': spec / 'atshamrock.dll',
               'ShamrockCIF.dll': spec / 'ShamrockCIF.dll'}
    digest = hashlib.sha256()
    for name, source in sources.items():
        data = source.read_bytes()
        pe_offset = struct.unpack_from('<I', data, 0x3c)[0]
        if data[pe_offset:pe_offset + 4] != b'PE\0\0' or struct.unpack_from('<H', data, pe_offset + 4)[0] != 0x8664:
            raise RuntimeError(f'Expected a 64-bit Andor DLL: {source}')
        digest.update(name.encode())
        digest.update(data)
    root = Path(cache_root) if cache_root else Path(os.environ['LOCALAPPDATA']) / 'pyconlyse' / 'andor-i2c'
    bundle = root / digest.hexdigest()[:24]
    bundle.mkdir(parents=True, exist_ok=True)
    for name, source in sources.items():
        target = bundle / name
        if target.exists():
            if target.read_bytes() != source.read_bytes():
                raise RuntimeError(f'Andor private SDK bundle changed: {target}')
        else:
            temporary = bundle / (name + '.' + uuid4().hex + '.tmp')
            shutil.copy2(source, temporary)
            os.replace(temporary, target)
    return str(bundle / 'atmcd32d.dll'), str(bundle)


class I2CShamrockOwner:
    """Called only under the CCD's lifecycle lock; no independent SDK owner."""
    def __init__(self, camera, andor, serial):
        self.camera, self.andor, self.serial = camera, andor, str(serial)
        self.spectrograph = None
        self.session = None

    def close(self):
        self.session = None
        if self.spectrograph is not None:
            self.spectrograph.close()
            self.spectrograph = None

    def dispatch(self, request):
        if request.get('serial') != self.serial:
            raise RuntimeError('I2C spectrograph identity does not match the configured owner')
        method = request['method']
        if method == 'open':
            if self.camera.acquisition_in_progress():
                raise RuntimeError('Stop Newton acquisition before opening the I2C spectrograph')
            if self.spectrograph is None:
                serials = list(self.andor.list_shamrock_spectrographs())
                if serials.count(self.serial) != 1:
                    raise RuntimeError(f'I2C spectrograph {self.serial} is not uniquely available: {serials}')
                spec = self.andor.ShamrockSpectrograph(idx=serials.index(self.serial))
                try:
                    spec._sync_with_SDK2 = True  # pylablib's shared camera-selection lock
                    if str(spec.get_device_info().serial_number) != self.serial:
                        raise RuntimeError('I2C spectrograph identity changed while opening')
                except Exception:
                    spec.close()
                    raise
                self.spectrograph = spec
            self.session = uuid4().hex
            return {'session': self.session,
                    'pixel_number': int(self.camera.get_detector_size()[0]),
                    'pixel_width_um': float(self.camera.get_pixel_size()[0]) * 1e6}
        if not self.session or request.get('session') != self.session:
            raise RuntimeError('I2C spectrograph session expired; reconnect through Prepare')
        if method == 'close':
            # Disconnect the facade, retain the native library until Newton
            # is explicitly released. A transient facade restart cannot shut
            # down the camera SDK or interrupt its cooling.
            self.session = None
            return None
        if method not in READ_METHODS | WRITE_METHODS:
            raise ValueError(f'Unsupported I2C spectrograph operation: {method}')
        if method in WRITE_METHODS and self.camera.acquisition_in_progress():
            raise RuntimeError('Stop Newton acquisition before changing I2C optical settings')
        result = getattr(self.spectrograph, method)(*request.get('args', []))
        if hasattr(result, '_asdict'):
            return result._asdict()
        if hasattr(result, 'tolist'):
            return result.tolist()
        return result


class CameraI2CSpectrograph:
    """pylablib-compatible narrow facade; never imports native Andor DLLs."""
    def __init__(self, proxy, serial):
        if not serial:
            raise ValueError('I2C spectrograph serial must be explicitly configured')
        self.proxy, self.serial, self.session = proxy, str(serial), None
        opened = self._call('open')
        self.session = opened['session']
        self.detector_geometry = opened

    def _call(self, method, *args):
        response = self.proxy.command_inout('I2CSpectrograph', json.dumps({
            'serial': self.serial, 'session': self.session, 'method': method, 'args': args,
        }, allow_nan=False))
        return json.loads(response)

    def close(self):
        if self.session is not None:
            self._call('close')
            self.session = None

    def __getattr__(self, method):
        if method not in READ_METHODS | WRITE_METHODS:
            raise AttributeError(method)
        def call(*args):
            result = self._call(method, *args)
            if method == 'get_device_info':
                return SimpleNamespace(**result)
            # Existing Tango metadata code also supports SDK tuples.
            if method == 'get_grating_info':
                return tuple(result[key] for key in ('lines', 'blaze_wavelength', 'home', 'offset'))
            return result
        return call
