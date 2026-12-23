"""The Windows FQDN is a local, opt-in hint during Util.init only."""

import json
import os
from types import SimpleNamespace

import pytest

from DeviceServers.base import tango_startup as startup


@pytest.fixture
def config(tmp_path):
    return SimpleNamespace(
        path=tmp_path / "tango_startup.local.json",
        argv=["DS_Test.py", "mock"],
        env={"TANGO_HOST": "127.0.0.1:10000"},
        policy={
            "tango_host": "127.0.0.1:10000",
            "fqdn": "Lab.example.org",
            "servers": ["DS_Test/mock"],
        },
    )


def configure(config):
    config.path.write_text(json.dumps(config.policy), encoding="utf-8-sig")
    return startup._configured_name(config.path, config.argv, config.env, lambda: "LAB")


def test_only_configured_server_on_verified_site_uses_hint(config):
    assert configure(config) == "lab.example.org"
    config.argv.append("-v4")
    assert configure(config) == "lab.example.org"
    config.argv += ["-nodb"]
    assert configure(config) is None
    config.argv = ["DS_Test.py", "different"]
    assert configure(config) is None
    config.argv = ["DS_Other.py", "mock"]
    assert configure(config) is None


@pytest.mark.parametrize(
    "change",
    [
        {"fqdn": "another.example.org"},
        {"fqdn": "lab.evil/other"},
        {"fqdn": "lab.\nexample.org"},
        {"fqdn": "127.0.0.1"},
        {"fqdn": "lab." + "a" * 64},
        {"fqdn": "lab"},
        {"fqdn": "lab..example"},
        {"fqdn": "lab.-invalid.org"},
        {"fqdn": None},
        {"servers": "DS_Test/mock"},
        {"tango_host": "remote:10000"},
    ],
)
def test_invalid_or_mismatched_policy_keeps_standard_startup(config, change):
    config.policy.update(change)
    assert configure(config) is None


def test_custom_endpoint_cluster_and_unavailable_config_keep_standard_startup(config):
    for contents in (None, b"[", b"[]", b"\xff"):
        if contents is not None:
            config.path.write_bytes(contents)
        assert startup._configured_name(config.path, config.argv, config.env, lambda: "lab") is None
    config.argv += ["-ORBendPoint", "giop:tcp:127.0.0.1:"]
    assert configure(config) is None
    config.argv = ["DS_Test.py", "mock"]
    config.env[startup._WINSOCK_NAME] = "owned"
    assert configure(config) is None
    assert config.env[startup._WINSOCK_NAME] == "owned"


def test_restore_before_devices_and_preserve_later_environment(monkeypatch):
    key = startup._WINSOCK_NAME
    monkeypatch.delenv(key, raising=False)

    def simulate(*, pre_init_callback):
        assert os.environ[key] == "lab.example.org"
        pre_init_callback()
        assert key not in os.environ
        monkeypatch.setenv(key, "set-by-device")
        return 17

    assert startup._run_with_name(simulate, "lab.example.org") == 17
    assert os.environ[key] == "set-by-device"


@pytest.mark.parametrize("fail", [False, True])
def test_abort_before_callback_also_restores_name(monkeypatch, fail):
    key = startup._WINSOCK_NAME
    monkeypatch.delenv(key, raising=False)

    def abort(**kwargs):
        assert os.environ[key] == "lab.example.org"
        if fail:
            raise RuntimeError("Util.init failed")

    if fail:
        with pytest.raises(RuntimeError, match="Util.init failed"):
            startup._run_with_name(abort, "lab.example.org")
    else:
        startup._run_with_name(abort, "lab.example.org")
    assert key not in os.environ


def test_version_and_platform_gate(monkeypatch, config):
    import tango

    configure(config)
    monkeypatch.setattr(startup, "_CONFIG", config.path)
    monkeypatch.setattr(startup, "sys", SimpleNamespace(argv=config.argv))
    monkeypatch.setattr(startup, "socket", SimpleNamespace(gethostname=lambda: "lab"))
    monkeypatch.setattr(startup, "os", SimpleNamespace(name="nt", environ=config.env))
    monkeypatch.setattr(tango, "Release", SimpleNamespace(version="10.0.4"), raising=False)

    def run(**kwargs):
        callback = kwargs.get("pre_init_callback")
        name = config.env.get(startup._WINSOCK_NAME)
        if callback:
            callback()
        return name

    assert startup.launch(run) == "lab.example.org"
    assert startup._WINSOCK_NAME not in config.env
    tango.Release.version = "9.4.0"
    assert startup.launch(run) is None
    tango.Release.version = "10.0.4"
    startup.os.name = "posix"
    assert startup.launch(run) is None
