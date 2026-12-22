"""Register the dedicated WS10 instance with Everest Starter once."""
import socket

from tango import Database, DbDevInfo, DbServerInfo

from DeviceServers.instruments.lecroy.wavesurfer import connect

NAME = "manip/scope/WS10"
SERVER = "DS_LeCroy/WS10"
ADDRESS = "10.20.30.199"
SERIAL = "LCRY0350N10087"


def main():
    if socket.gethostname().lower().split(".")[0] != "everest":
        raise RuntimeError("Run on Everest")
    db = Database()
    if db.get_db_host() != "10.20.30.202" or int(db.get_db_port()) != 10000:
        raise RuntimeError("Unexpected Tango database")
    if db.get_server_list(SERVER).value_string or db.get_device_member(NAME).value_string:
        raise RuntimeError("Already registered. Existing Tango configuration left unchanged.")
    with connect(ADDRESS, SERIAL) as scope:
        print(scope.identity)
    info = DbDevInfo()
    info.name, info._class, info.server = NAME, "DS_LeCroy", SERVER
    db.add_device(info)
    db.put_device_property(NAME, {"host": ADDRESS, "serial": SERIAL, "port": 1861, "timeout_s": 5.0})
    server = DbServerInfo()
    server.name, server.host = SERVER, socket.getfqdn()
    server.mode, server.level = 1, 5
    db.put_server_info(server)
    print(NAME, SERVER, server.host)


if __name__ == "__main__":
    main()
