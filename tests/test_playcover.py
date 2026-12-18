"""Exercise PlayTools connections without opening a socket or touching a real app."""

from unittest.mock import Mock

import pytest

from maa_mcp import control, playcover
from maa_mcp.core import ControllerType, controller_info_registry, object_registry


def call(tool, *args, **kwargs):
    return getattr(tool, "fn", tool)(*args, **kwargs)


@pytest.fixture
def factory(monkeypatch):
    monkeypatch.setattr(playcover.platform, "system", lambda: "Darwin")
    factory = Mock()
    monkeypatch.setattr(
        playcover.maa_controller, "PlayCoverController", factory, raising=False
    )
    return factory


@pytest.mark.parametrize("options, port", [({}, 1717), ({"port": 1718}, 1718)])
def test_connect_and_restrict_input(factory, options, port):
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
