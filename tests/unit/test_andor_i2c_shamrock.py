"""Software-only regression for shared Newton/I2C ownership and SDK loading."""
import json
import struct
from types import SimpleNamespace

import pytest

from DeviceServers.andor.i2c_shamrock import (
    CameraI2CSpectrograph, I2CShamrockOwner, prepare_i2c_libraries,
)
from DeviceServers.andor.pylablib_backend import _normalize_dll_root


def sdk_owner(serials=('SR0278',), actual='SR0278'):
    calls = []
    camera = SimpleNamespace(
        acquisition_in_progress=lambda: False,
        get_detector_size=lambda: (1024, 256), get_pixel_size=lambda: (26e-6, 26e-6),
    )
    spec = SimpleNamespace(
        close=lambda: calls.append('native_close'),
        get_device_info=lambda: SimpleNamespace(serial_number=actual),
        get_wavelength=lambda: 540.93e-9,
        set_wavelength=lambda value: calls.append(('wavelength', value)),
    )
    andor = SimpleNamespace(
        list_shamrock_spectrographs=lambda: serials,
        ShamrockSpectrograph=lambda idx: calls.append(('open', idx)) or spec,
    )
    return I2CShamrockOwner(camera, andor, 'SR0278'), calls


def request(owner, method, session=None, **kwargs):
    return owner.dispatch(dict(serial='SR0278', session=session, method=method, **kwargs))


def test_i2c_uses_pinned_serial_and_actual_detector_geometry():
    owner, calls = sdk_owner(('KY-3804', 'SR0278'))
    opened = request(owner, 'open')
    assert calls == [('open', 1)]
    assert opened['pixel_number'] == 1024
    assert opened['pixel_width_um'] == pytest.approx(26)
    assert owner.spectrograph._sync_with_SDK2 is True


@pytest.mark.parametrize('serials', [[], ['KY-3804'], ['SR0278', 'SR0278']])
def test_absent_or_ambiguous_i2c_never_opens_another_device(serials):
    owner, calls = sdk_owner(serials)
    with pytest.raises(RuntimeError, match='uniquely available'):
        request(owner, 'open')
    assert calls == []


def test_identity_changed_during_open_releases_only_failed_handle():
    owner, calls = sdk_owner(actual='KY-3804')
    with pytest.raises(RuntimeError, match='identity changed'):
        request(owner, 'open')
    assert calls == [('open', 0), 'native_close']
    assert owner.spectrograph is None


def test_facade_close_retains_native_owner_and_rejects_stale_client():
    owner, calls = sdk_owner()
    old = request(owner, 'open')['session']
    request(owner, 'close', old)
    assert calls == [('open', 0)]
    current = request(owner, 'open')['session']
    with pytest.raises(RuntimeError, match='session expired'):
        request(owner, 'close', old)
    assert request(owner, 'get_wavelength', current) == 540.93e-9
    owner.close()
    assert calls == [('open', 0), 'native_close']


def test_acquisition_blocks_optical_mutation_without_interrupting_camera():
    owner, calls = sdk_owner()
    session = request(owner, 'open')['session']
    owner.camera.acquisition_in_progress = lambda: True
    with pytest.raises(RuntimeError, match='Stop Newton acquisition'):
        request(owner, 'set_wavelength', session, args=[600e-9])
    with pytest.raises(RuntimeError, match='Stop Newton acquisition'):
        request(owner, 'open')
    assert calls == [('open', 0)]


def test_allowlist_rejects_raw_sdk_and_eeprom_calls():
    owner, calls = sdk_owner()
    session = request(owner, 'open')['session']
    for method in ('ShutDown', 'I2CWrite', 'ShamrockEepromSetOpticalParams', '__getattribute__'):
        with pytest.raises(ValueError, match='Unsupported'):
            request(owner, method, session)
    assert calls == [('open', 0)]


def test_wrong_serial_rejected_before_native_access():
    owner, calls = sdk_owner()
    with pytest.raises(RuntimeError, match='identity'):
        owner.dispatch(dict(serial='KY-3804', method='open'))
    assert calls == []


def test_tango_facade_roundtrip_owns_no_native_library():
    owner, calls = sdk_owner()
    proxy = SimpleNamespace(command_inout=lambda command, payload: json.dumps(owner.dispatch(json.loads(payload))))
    facade = CameraI2CSpectrograph(proxy, 'SR0278')
    assert facade.get_wavelength() == 540.93e-9
    assert facade.detector_geometry['pixel_number'] == 1024
    facade.close()
    assert calls == [('open', 0)]


def vendor_dll(path, marker=b'camera', machine=0x8664):
    data = bytearray(128)
    struct.pack_into('<I', data, 0x3c, 64)
    data[64:68] = b'PE\0\0'
    struct.pack_into('<H', data, 68, machine)
    path.write_bytes(data + marker)


def test_private_bundle_uses_matching_64bit_sdk_under_legacy_module_name(tmp_path):
    sdk, spec = tmp_path / 'sdk', tmp_path / 'spec'
    sdk.mkdir(); spec.mkdir()
    vendor_dll(sdk / 'atmcd64d.dll')
    for name in ('ShamrockCIF.dll', 'atshamrock.dll'):
        vendor_dll(spec / name, name.encode())
    dll, bundle = prepare_i2c_libraries(sdk, spec, tmp_path / 'cache')
    from pathlib import Path
    assert Path(dll).name == 'atmcd32d.dll'
    assert Path(dll).read_bytes() == (sdk / 'atmcd64d.dll').read_bytes()
    assert _normalize_dll_root(dll) == dll
    assert prepare_i2c_libraries(sdk, spec, tmp_path / 'cache') == (dll, bundle)
    Path(dll).write_bytes(b'changed')
    with pytest.raises(RuntimeError, match='bundle changed'):
        prepare_i2c_libraries(sdk, spec, tmp_path / 'cache')


def test_32bit_sdk_is_rejected_before_any_staging(tmp_path):
    vendor_dll(tmp_path / 'atmcd64d.dll', machine=0x14c)
    with pytest.raises(RuntimeError, match='64-bit'):
        prepare_i2c_libraries(tmp_path, tmp_path, tmp_path / 'cache')
    assert not (tmp_path / 'cache').exists()
