"""Register the separate VD2 LImA endpoint. Never rewrite an existing device."""

import tango

DEVICE = "vd2/camera/lima"
CLASS = "DS_HAMAMATSU_LIMA"
SERVER = CLASS + "/standalone"
PROPERTIES = {
    "detector_backend": ["hamamatsu"],
    "detector_serial": ["303256"],
    "backup_device": ["vd2/camera/dcam"],
    "live_mcp_gain_max": ["0"],
}


def register(db):
    backup = db.get_device_info(PROPERTIES["backup_device"][0])
    if backup.class_name != "DS_HAMAMATSU_DCAM":
        raise RuntimeError(
            "The VD2 backup camera is missing or belongs to a different class"
        )
    if "lima" not in db.get_device_member("vd2/camera/*"):
        if list(db.get_server_list(SERVER)):
            raise RuntimeError(f"Existing server {SERVER} requires review")
        info = tango.DbDevInfo()
        info.name, info._class, info.server = DEVICE, CLASS, SERVER
        db.add_device(info)
        db.put_device_property(DEVICE, PROPERTIES)
    existing = db.get_device_info(DEVICE)
    if existing.class_name != CLASS or existing.ds_full_name != SERVER:
        raise RuntimeError(f"Refusing to overwrite {DEVICE}")
    values = db.get_device_property(DEVICE, list(PROPERTIES))
    if any(list(values[key]) != expected for key, expected in PROPERTIES.items()):
        raise RuntimeError(
            "Existing LImA properties differ. No properties overwritten."
        )
    print(SERVER, DEVICE, values)


if __name__ == "__main__":
    register(tango.Database())
