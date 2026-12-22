#!/usr/bin/env python
from __future__ import print_function

import argparse
import os
import sys

from elyse_agent.audit import AuditLog
from elyse_agent.channel_registry import ChannelRegistry
from elyse_agent.commands import CommandRouter
from elyse_agent.config import load_config
from elyse_agent.daqmx_backend import DaqmxBackend
from elyse_agent.service import AgentServer
from elyse_agent.simulator import SimulatedBackend
from elyse_agent.state import AgentState


def build_agent(config):
    audit = AuditLog(config["audit_path"])
    registry = ChannelRegistry(config["data_path"]).load()
    if config["mode"] == "simulation":
        backend = SimulatedBackend()
    else:
        backend = DaqmxBackend(allow_hardware_writes=False)
    state = AgentState(config)
    router = CommandRouter(backend, state, registry, audit)
    server = AgentServer(
        (config["bind_host"], config["command_port"]),
        router,
        config["max_frame_bytes"],
        config["socket_timeout_seconds"],
    )
    return server, audit


def parse_args(argv):
    parser = argparse.ArgumentParser(description="ELYSE acquisition XP agent")
    parser.add_argument(
        "--config",
        default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.xp.json"),
        help="path to JSON configuration",
    )
    parser.add_argument(
        "--discover-once",
        action="store_true",
        help="enumerate NI-DAQmx devices without creating tasks, print JSON, and exit",
    )
    parser.add_argument(
        "--initialize-simulation",
        action="store_true",
        help="initialize the non-hardware simulation before serving",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    config = load_config(args.config)
    server, audit = build_agent(config)
    audit.write(
        "agent_initialized",
        mode=config["mode"],
        bind_host=config["bind_host"],
        command_port=config["command_port"],
        hardware_writes_allowed=False,
    )
    if args.initialize_simulation:
        if config["mode"] != "simulation":
            raise RuntimeError("--initialize-simulation requires simulation mode")
        initialization = server.router.backend.initialize()
        audit.write("simulation_initialized", detail=initialization)
    if args.discover_once:
        import json

        result = server.router.backend.discover()
        print(json.dumps(result, indent=2, sort_keys=True))
        audit.write("discover_once_completed", device_count=len(result["devices"]))
        server.server_close()
        return 0
    print("ELYSE acquisition agent listening on {0}:{1}".format(*server.server_address))
    print("mode={0}; hardware writes are blocked".format(config["mode"]))
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        audit.write("agent_stopped")
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
