"""Exercise PlayTools connections without opening a socket or touching a real app."""

from threading import Event, current_thread
from unittest.mock import Mock

import pytest

from maa_mcp import control, playcover
from maa_mcp.core import ControllerType, controller_info_registry, object_registry


def call(tool, *args, **kwargs):
    return getattr(tool, "fn", tool)(*args, **kwargs)


@pytest.fixture
def factory(monkeypatch):
    monkeypatch.setattr(playcover.platform, "system", lambda: "Darwin")
    monkeypatch.delenv("MAA_MCP_PLAYCOVER_PORTS", raising=False)
    factory = Mock()
    monkeypatch.setattr(
        playcover.maa_controller, "PlayCoverController", factory, raising=False
    )
    return factory


@pytest.mark.parametrize("options, port", [({}, 1717), ({"port": 1718}, 1718)])
def test_connect_and_restrict_input(factory, options, port, monkeypatch):
    if options:
        monkeypatch.setenv("MAA_MCP_PLAYCOVER_PORTS", "1717, 1718")
    cid = call(playcover.connect_playcover, "org.example.app", **options)
    try:
        address = f"127.0.0.1:{port}"
        factory.assert_called_once_with(address, "org.example.app")
        assert object_registry.get(cid) is factory.return_value
        info = controller_info_registry[cid]
        assert info.controller_type == ControllerType.PLAYCOVER
        assert info.connection_params == {
            "address": address,
            "bundle_id": "org.example.app",
            "target_short_side": 720,
        }

        controller = factory.return_value
        controller.reset_mock()
        assert call(control.input_text, cid, "test") is False
        assert call(control.click_key, cid, 13) is False
        assert "PlayCover" in call(control.keyboard_shortcut, cid, [162], 65)
        assert "swipe" in call(control.scroll, cid, 0, 120)
        assert not controller.mock_calls
    finally:
        object_registry.unregister(cid)
        controller_info_registry.pop(cid, None)


@pytest.mark.parametrize("port", [0, -1, 65536, True, 1.5])
def test_invalid_port(factory, port):
    with pytest.raises(ValueError, match="port"):
        call(playcover.connect_playcover, "org.example.app", port=port)
    factory.assert_not_called()


@pytest.mark.parametrize("bundle_id", ["", "  ", "app\x00id"])
def test_invalid_bundle_id(factory, bundle_id):
    with pytest.raises(ValueError, match="bundle_id"):
        call(playcover.connect_playcover, bundle_id)
    factory.assert_not_called()


def test_failed_connection_leaves_both_registries_unchanged(factory):
    factory.return_value.post_connection.return_value.wait.return_value.succeeded = False
    objects = object_registry.list()
    metadata = controller_info_registry.copy()
    assert call(playcover.connect_playcover, "org.example.app") is None
    assert object_registry.list() == objects
    assert controller_info_registry == metadata


def test_unsupported_host(monkeypatch, factory):
    monkeypatch.setattr(playcover.platform, "system", lambda: "Linux")
    with pytest.raises(RuntimeError, match="macOS"):
        call(playcover.connect_playcover, "org.example.app")
    factory.assert_not_called()


def test_old_framework(monkeypatch, factory):
    monkeypatch.delattr(playcover.maa_controller, "PlayCoverController")
    with pytest.raises(RuntimeError, match="Upgrade maafw"):
        call(playcover.connect_playcover, "org.example.app")


@pytest.mark.parametrize("allowed, port", [(None, 1718), ("1718", 1717), ("", 1717)])
def test_reject_unapproved_port_before_construction(factory, monkeypatch, allowed, port):
    if allowed is not None:
        monkeypatch.setenv("MAA_MCP_PLAYCOVER_PORTS", allowed)
    with pytest.raises(ValueError, match="MAA_MCP_PLAYCOVER_PORTS"):
        call(playcover.connect_playcover, "org.example.app", port=port)
    factory.assert_not_called()


def test_disconnected_peer_is_not_registered(factory):
    factory.return_value.connected = False
    assert call(playcover.connect_playcover, "org.example.app") is None


def test_timeout_prevents_duplicate_work_and_late_registration(factory, monkeypatch):
    release = Event()
    started = Event()
    workers = []

    def stall():
        workers.append(current_thread())
        started.set()
        assert release.wait(3)
        return Mock(succeeded=True)

    factory.return_value.post_connection.return_value.wait.side_effect = stall
    monkeypatch.setattr(playcover, "_CONNECT_TIMEOUT", 0.05)
    objects = object_registry.list()
    metadata = controller_info_registry.copy()
    try:
        assert call(playcover.connect_playcover, "org.example.app") is None
        assert started.wait(1)
        assert call(playcover.connect_playcover, "org.example.app") is None
        factory.assert_called_once()
    finally:
        release.set()
        for worker in workers:
            worker.join(1)
            assert not worker.is_alive()
    assert 1717 not in playcover._pending
    assert object_registry.list() == objects
    assert controller_info_registry == metadata


@pytest.mark.parametrize("outcome", ["failure", "late_success", "error"])
def test_port_reserved_until_discarded_controller_is_destroyed(monkeypatch, outcome):
    started = Event()
    finish_setup = Event()
    destroying = Event()
    finish_cleanup = Event()
    workers = []

    class Controller:
        connected = True

        def __init__(self, address, bundle_id):
            workers.append(current_thread())

        def __del__(self):
            destroying.set()
            finish_cleanup.wait(3)

    def setup(controller, size):
        started.set()
        if outcome == "late_success":
            assert finish_setup.wait(3)
            return True
        if outcome == "error":
            raise RuntimeError("setup failed")
        return False

    monkeypatch.setattr(playcover.platform, "system", lambda: "Darwin")
    monkeypatch.setenv("MAA_MCP_PLAYCOVER_PORTS", "1717")
    monkeypatch.setattr(
        playcover.maa_controller, "PlayCoverController", Controller, raising=False
    )
    monkeypatch.setattr(playcover, "setup_controller", setup)
    monkeypatch.setattr(playcover, "_CONNECT_TIMEOUT", 0.05)
    objects = object_registry.list()
    metadata = controller_info_registry.copy()
    try:
        assert call(playcover.connect_playcover, "org.example.app") is None
        assert started.wait(1)
        finish_setup.set()
        assert destroying.wait(1)
        assert call(playcover.connect_playcover, "org.example.app") is None
        assert len(workers) == 1
    finally:
        finish_setup.set()
        finish_cleanup.set()
        for worker in workers:
            worker.join(1)
            assert not worker.is_alive()
    assert 1717 not in playcover._pending
    assert object_registry.list() == objects
    assert controller_info_registry == metadata
