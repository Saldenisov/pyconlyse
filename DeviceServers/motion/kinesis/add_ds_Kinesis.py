"""Register only the Elysium2 KST101 shared by V0 and VD2."""
from tango import Database, DbDevInfo, DbServerInfo

DEVICE = "elyse/motorized_devices/ND_FILTER"
SERVER = "DS_Kinesis/ND"


def register(db):
    host = db.get_server_info("DS_Zaber/1_Zaber").host
    if host.lower().split(".")[0] != "elysium2":
        raise RuntimeError("Verify the Elysium2 Starter host first")
    if any(n.lower() == SERVER.lower() for n in db.get_server_list("*")):
        raise RuntimeError("Kinesis instance already registered. No changes.")
    if "nd_filter" in {i.lower() for i in db.get_device_member("elyse/motorized_devices/*")}:
        raise RuntimeError("Device name already registered. No changes.")
    info = DbDevInfo()
    info.name, info.server, info._class = DEVICE, SERVER, "DS_Kinesis"
    db.add_device(info)
    server = DbServerInfo()
    server.name, server.host = SERVER, host
    server.mode, server.level = 1, 2
    db.put_server_info(server)
    print(f"Registered {DEVICE} on {host} as {SERVER}")


if __name__ == "__main__":
    register(Database())

