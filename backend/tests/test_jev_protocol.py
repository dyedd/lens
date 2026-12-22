from __future__ import annotations

from lens_gateway.core.model_protocols import (
    ENDPOINT_KIND_PROTOCOLS,
    NON_CHAT_PROTOCOL_ORDER,
    chat_probe_order,
    non_chat_model_protocol,
    parse_declared_protocols,
)
from lens_gateway.core.protocol_reachability import (
    CHAT_PROTOCOLS,
    can_reach_protocol,
    infer_client_protocols,
)
from lens_gateway.models.protocols import ProtocolKind


def test_jev_protocol_metadata_and_reachability() -> None:
    assert ProtocolKind.JEV.value == "jev"
    assert ENDPOINT_KIND_PROTOCOLS["jev"] is ProtocolKind.JEV
    assert ProtocolKind.JEV in NON_CHAT_PROTOCOL_ORDER
    assert ProtocolKind.JEV not in CHAT_PROTOCOLS
    assert can_reach_protocol(ProtocolKind.JEV, ProtocolKind.JEV)
    for other in CHAT_PROTOCOLS:
        assert not can_reach_protocol(other, ProtocolKind.JEV)
        assert not can_reach_protocol(ProtocolKind.JEV, other)
    assert infer_client_protocols([ProtocolKind.JEV]) == [ProtocolKind.JEV]


def test_jev_protocol_detection_hints() -> None:
    for endpoint in ("jev", "systemone", "/v1/systemone"):
        assert parse_declared_protocols({"supported_endpoints": [endpoint]}) == [
            ProtocolKind.JEV
        ]
    assert parse_declared_protocols({"supported_endpoint_types": ["jev"]}) == [
        ProtocolKind.JEV
    ]
    for name in ("jev-latest", "jev-preview", "jev-1.16.0", "provider/jev-latest"):
        assert non_chat_model_protocol(name) is ProtocolKind.JEV
    assert non_chat_model_protocol("prime-jev") is None
    assert ProtocolKind.JEV not in chat_probe_order("jev-latest")
