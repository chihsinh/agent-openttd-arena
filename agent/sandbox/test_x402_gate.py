"""Smoke tests for the x402 payment gate.

Run: python3 -m agent.sandbox.test_x402_gate
or:  python3 agent/sandbox/test_x402_gate.py

Stdlib only. No network — gateway mode is exercised against a fake stub
HTTP server on 127.0.0.1.
"""
from __future__ import annotations

import ast
import http.server
import importlib
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

# Make `agent.sandbox` importable when run directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _reload_gate():
    # Re-import so env-var changes (X402_MODE, prices) take effect.
    import agent.sandbox.x402_gate as g
    return importlib.reload(g)


# ---------------------------------------------------------------------------
# Disabled mode (default).
# ---------------------------------------------------------------------------

def test_disabled_mode_lets_paid_tool_through():
    for k in ("X402_MODE", "X402_ENABLED", "X402_GATEWAY_URL"):
        os.environ.pop(k, None)
    g = _reload_gate()
    ok, err = g.check_payment("dispatch_route", {})
    assert ok and err is None, f"disabled mode should pass paid tool: {err}"
    ok, err = g.check_payment("game_state", {})
    assert ok and err is None
    print("PASS: disabled mode lets paid tool through")


# ---------------------------------------------------------------------------
# Mock mode.
# ---------------------------------------------------------------------------

def test_mock_mode_rejects_no_token():
    os.environ["X402_MODE"] = "mock"
    g = _reload_gate()
    ok, err = g.check_payment("dispatch_route", {})
    assert not ok and err and err["error"] == "402 Payment Required"
    assert err["price_usdc"] == 0.05
    assert err["price_mcents"] == 5000  # 0.05 USDC = 5000 mcents
    print("PASS: mock mode rejects missing token with 402")


def test_mock_mode_accepts_test_token():
    os.environ["X402_MODE"] = "mock"
    g = _reload_gate()
    ok, err = g.check_payment("dispatch_route", {"_payment_token": "mcp_test_abc"})
    assert ok and err is None
    print("PASS: mock mode accepts mcp_test_* tokens")


def test_mock_mode_rejects_garbage_token():
    os.environ["X402_MODE"] = "mock"
    g = _reload_gate()
    ok, err = g.check_payment("dispatch_route", {"_payment_token": "lol"})
    assert not ok and err
    print("PASS: mock mode rejects non-test tokens")


def test_mock_mode_lets_free_tools_through():
    os.environ["X402_MODE"] = "mock"
    g = _reload_gate()
    for name in ("game_state", "list_companies", "list_towns",
                 "list_vehicles", "list_stations"):
        ok, err = g.check_payment(name, {})
        assert ok and err is None, f"free tool {name} should pass"
    print("PASS: mock mode lets all free tools through")


# ---------------------------------------------------------------------------
# Gateway mode against a stub HTTP server.
# ---------------------------------------------------------------------------

class _StubGatewayHandler(http.server.BaseHTTPRequestHandler):
    """Mimics create-mcpay: 200 if Authorization is `Bearer mcp_good_*`,
    402 if `mcp_broke_*`, 401 otherwise."""

    def log_message(self, *a, **k):  # silence
        pass

    def do_POST(self):
        auth = self.headers.get("Authorization", "")
        token = auth[len("Bearer "):].strip() if auth.startswith("Bearer ") else ""
        body_len = int(self.headers.get("Content-Length", "0") or 0)
        _ = self.rfile.read(body_len)  # drain
        if token.startswith("mcp_good_"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
            return
        if token.startswith("mcp_broke_"):
            self.send_response(402)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error":"insufficient"}')
            return
        self.send_response(401)
        self.end_headers()
        self.wfile.write(b'{"error":"unauthorized"}')


def _spawn_stub() -> tuple[http.server.HTTPServer, str]:
    srv = http.server.HTTPServer(("127.0.0.1", 0), _StubGatewayHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{port}"


def test_gateway_mode_accepts_funded_token():
    srv, url = _spawn_stub()
    try:
        os.environ["X402_MODE"] = "gateway"
        os.environ["X402_GATEWAY_URL"] = url
        g = _reload_gate()
        ok, err = g.check_payment("dispatch_route", {"_payment_token": "mcp_good_xyz"})
        assert ok and err is None, f"funded token should pass: {err}"
        print("PASS: gateway mode accepts a funded token")
    finally:
        srv.shutdown()


def test_gateway_mode_rejects_broke_token():
    srv, url = _spawn_stub()
    try:
        os.environ["X402_MODE"] = "gateway"
        os.environ["X402_GATEWAY_URL"] = url
        g = _reload_gate()
        ok, err = g.check_payment("send_chat", {"_payment_token": "mcp_broke_xyz"})
        assert not ok and err and err["error"] == "402 Payment Required"
        print("PASS: gateway mode rejects a broke token (402)")
    finally:
        srv.shutdown()


def test_gateway_mode_rejects_unauth_token():
    srv, url = _spawn_stub()
    try:
        os.environ["X402_MODE"] = "gateway"
        os.environ["X402_GATEWAY_URL"] = url
        g = _reload_gate()
        ok, err = g.check_payment("rcon", {"_payment_token": "deadbeef"})
        assert not ok and err
        print("PASS: gateway mode rejects an unauthorized token (401)")
    finally:
        srv.shutdown()


def test_gateway_mode_missing_url():
    os.environ["X402_MODE"] = "gateway"
    os.environ.pop("X402_GATEWAY_URL", None)
    g = _reload_gate()
    ok, err = g.check_payment("rcon", {"_payment_token": "mcp_anything"})
    assert not ok and err
    assert "X402_GATEWAY_URL" in err.get("reason", "")
    print("PASS: gateway mode 402s when X402_GATEWAY_URL is unset")


# ---------------------------------------------------------------------------
# Legacy alias: X402_ENABLED=true.
# ---------------------------------------------------------------------------

def test_legacy_enabled_true_means_gateway():
    os.environ.pop("X402_MODE", None)
    os.environ["X402_ENABLED"] = "true"
    os.environ.pop("X402_GATEWAY_URL", None)
    g = _reload_gate()
    # gateway mode without URL should reject paid tools
    ok, err = g.check_payment("pause", {})
    assert not ok and err and err["error"] == "402 Payment Required"
    print("PASS: legacy X402_ENABLED=true acts as gateway mode")


# ---------------------------------------------------------------------------
# Pricing override.
# ---------------------------------------------------------------------------

def test_price_override_via_env():
    os.environ.pop("X402_MODE", None)
    os.environ["X402_PRICES_OVERRIDE_JSON"] = json.dumps({"send_chat": 0.005})
    g = _reload_gate()
    assert g.price_usdc("send_chat") == 0.005
    assert g.price_usdc("dispatch_route") == 0.05  # unchanged
    os.environ.pop("X402_PRICES_OVERRIDE_JSON", None)
    print("PASS: price override JSON env var works")


def test_chain_currency_config_for_robinhood():
    # Default is Base/USDC for back-compat.
    for k in ("X402_CHAIN", "X402_CURRENCY", "X402_MODE"):
        os.environ.pop(k, None)
    g = _reload_gate()
    req = g._payment_required("dispatch_route", 0.05)
    assert req["chain"] == "base" and req["currency"] == "USDC", req
    # Configured for Robinhood Chain + USDG.
    os.environ["X402_CHAIN"] = "robinhood-chain"
    os.environ["X402_CURRENCY"] = "USDG"
    g = _reload_gate()
    req = g._payment_required("rcon", 0.10)
    assert req["chain"] == "robinhood-chain" and req["currency"] == "USDG", req
    assert "robinhood-chain" in g.status_summary()
    os.environ.pop("X402_CHAIN", None)
    os.environ.pop("X402_CURRENCY", None)
    print("PASS: chain/currency configurable for Robinhood Chain (USDG/HERO)")


# ---------------------------------------------------------------------------
# mcp_server integration: tools/list shows price hints in gateway mode.
# ---------------------------------------------------------------------------

def test_mcp_server_annotates_paid_tools_in_list():
    os.environ["X402_MODE"] = "mock"
    _reload_gate()
    # Reload mcp_server too so it picks up the gate state.
    import agent.sandbox.mcp_server as m
    m = importlib.reload(m)
    annotated = m._annotated_tools()
    by_name = {t["name"]: t for t in annotated}
    # paid tool gets a price tag + _payment_token in schema
    action = by_name["build_road_segment"]
    assert "x402" in action["description"].lower(), action["description"]
    assert "_payment_token" in action["inputSchema"]["properties"]
    # free tool is untouched
    free = by_name["game_state"]
    assert "x402" not in free["description"].lower()
    assert "_payment_token" not in (free["inputSchema"].get("properties") or {})
    print("PASS: tools/list annotates paid tools with x402 hints")


def test_build_road_segment_waits_for_executor_result():
    os.environ["X402_MODE"] = "disabled"
    os.environ.pop("X402_ENABLED", None)
    _reload_gate()
    import agent.sandbox.mcp_server as m
    m = importlib.reload(m)

    class _StubClient:
        request = None
        action_result = None

        def send_gs(self, payload):
            self.request = json.loads(payload)

        def drain_gs_events(self):
            if self.request is None:
                return []
            return [
                {"kind": "action_queued", "id": self.request["id"]},
                dict(self.action_result, id=self.request["id"]),
            ]

    client = _StubClient()
    client.action_result = {
        "kind": "action_result",
        "ok": True,
        "code": 0,
        "value": -1,
    }
    m.get_client = lambda: client  # type: ignore
    response = m.call_tool("build_road_segment", {"from": 123, "to": 124})
    result = json.loads(response["content"][0]["text"])

    assert client.request is not None
    assert client.request["cmd"] == "action"
    assert client.request["op"] == "build_road_segment"
    assert client.request["from"] == 123 and client.request["to"] == 124
    assert result["kind"] == "action_result" and result["ok"] is True

    client.action_result = {
        "kind": "action_result",
        "ok": False,
        "code": 1,
        "value": -1,
        "error": "Road construction is not allowed",
    }
    response = m.call_tool("build_road_segment", {"from": 124, "to": 125})
    result = json.loads(response["content"][0]["text"])
    assert result["ok"] is False
    assert result["error"] == "Road construction is not allowed"
    print("PASS: build_road_segment waits for its Executor result")


def test_executor_actions_are_listed_and_dispatched():
    os.environ["X402_MODE"] = "disabled"
    os.environ.pop("X402_ENABLED", None)
    gate = _reload_gate()
    import agent.sandbox.mcp_server as m
    m = importlib.reload(m)

    action_args = {
        "build_road_segment": {"from": 123, "to": 124},
        "build_bus_stop": {"tile": 123, "front": 124},
        "build_depot": {"tile": 123, "front": 124},
        "buy_bus": {"depot": 123, "engine": 1},
        "clone_bus": {"depot": 123, "vehicle": 2},
        "add_full_load_order": {"vehicle": 2, "station": 3},
        "start_stop_vehicle": {"vehicle": 2},
        "send_vehicle_to_depot": {"vehicle": 2},
        "sell_vehicle": {"vehicle": 2},
    }

    class _StubClient:
        request = None

        def send_gs(self, payload):
            self.request = json.loads(payload)

        def drain_gs_events(self):
            if self.request is None:
                return []
            return [
                {"kind": "action_queued", "id": self.request["id"]},
                {
                    "kind": "action_result",
                    "id": self.request["id"],
                    "ok": True,
                    "code": 0,
                    "value": -1,
                },
            ]

    client = _StubClient()
    m.get_client = lambda: client  # type: ignore
    listed_tools = {tool["name"] for tool in m.TOOLS}
    benchmark_path = Path(__file__).resolve().parents[2] / "benchmark" / "benchmark_runner.py"
    benchmark_tree = ast.parse(benchmark_path.read_text(encoding="utf-8"))
    tools_assignment = next(
        node for node in benchmark_tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "tools"
                for target in node.targets)
    )
    benchmark_tools = ast.literal_eval(tools_assignment.value)
    benchmark_tools_by_name = {
        tool["function"]["name"]: tool["function"]["parameters"]
        for tool in benchmark_tools
    }
    assert set(benchmark_tools_by_name) == set(action_args)

    for action_name, arguments in action_args.items():
        assert action_name in listed_tools
        assert gate.is_paid_tool(action_name)
        schema = benchmark_tools_by_name[action_name]
        assert set(schema["properties"]) == set(arguments)
        assert set(schema["required"]) == set(arguments)
        client.request = None
        response = m.call_tool(action_name, arguments)
        result = json.loads(response["content"][0]["text"])
        assert client.request is not None
        assert client.request["op"] == action_name
        assert {key: client.request[key] for key in arguments} == arguments
        assert result["kind"] == "action_result" and result["ok"] is True

    response = m.call_tool("buy_bus", {"depot": True, "engine": 1})
    result = json.loads(response["content"][0]["text"])
    assert result["ok"] is False
    assert "non-negative 32-bit integer" in result["error"]
    print("PASS: all Executor actions are listed and dispatched")


def test_generated_bridge_matches_executor_action_specs():
    from agent.sandbox.bridge_gs import generate_bridge_with_towns
    import agent.sandbox.mcp_server as m

    with tempfile.TemporaryDirectory() as output_dir:
        metadata = generate_bridge_with_towns([], "action-test", Path(output_dir))
        main_source = (Path(metadata["path"]) / "main.nut").read_text(encoding="utf-8")

    assert "function QueueExecutorAction(obj)" in main_source
    for action_name, action in m.EXECUTOR_ACTIONS.items():
        expected_arguments = "[" + ", ".join(
            f'"{argument}"' for argument in action["arguments"]
        ) + "]"
        assert (
            f'{action_name} = {{ code = "{action["code"]}", '
            f"arguments = {expected_arguments} }}"
        ) in main_source
    print("PASS: generated bridge matches the MCP action protocol")


def test_mcp_server_call_tool_blocks_paid_without_token():
    """Verify the dispatcher rejects a paid tool with no token, BEFORE
    touching the OpenTTD admin client."""
    os.environ["X402_MODE"] = "mock"
    _reload_gate()
    import agent.sandbox.mcp_server as m
    m = importlib.reload(m)

    # Stub get_client so we never actually connect to OpenTTD.
    sentinel = {"called": False}

    def _stub_client():
        sentinel["called"] = True
        raise AssertionError("get_client should NOT be called when payment fails")

    m.get_client = _stub_client  # type: ignore
    res = m.call_tool("dispatch_route", {"from_town": "A", "to_town": "B"})
    text = res["content"][0]["text"]
    assert "402" in text, text
    assert not sentinel["called"], "client was called despite payment failure"
    print("PASS: call_tool blocks paid tool without token before touching admin client")


def test_mcp_server_call_tool_strips_payment_token():
    """The _payment_token must not leak into the tool implementation."""
    os.environ["X402_MODE"] = "mock"
    _reload_gate()
    import agent.sandbox.mcp_server as m
    m = importlib.reload(m)

    seen_args: dict = {}

    class _StubClient:
        def rcon(self, cmd):
            seen_args["cmd"] = cmd

    m.get_client = lambda: _StubClient()  # type: ignore
    m.call_tool("send_chat", {"message": "hi", "_payment_token": "mcp_test_x"})
    assert "_payment_token" not in seen_args.get("cmd", "")
    assert "hi" in seen_args.get("cmd", "")
    print("PASS: _payment_token is stripped before tool body runs")


# ---------------------------------------------------------------------------

def main() -> int:
    tests = [
        test_disabled_mode_lets_paid_tool_through,
        test_mock_mode_rejects_no_token,
        test_mock_mode_accepts_test_token,
        test_mock_mode_rejects_garbage_token,
        test_mock_mode_lets_free_tools_through,
        test_gateway_mode_accepts_funded_token,
        test_gateway_mode_rejects_broke_token,
        test_gateway_mode_rejects_unauth_token,
        test_gateway_mode_missing_url,
        test_legacy_enabled_true_means_gateway,
        test_price_override_via_env,
        test_chain_currency_config_for_robinhood,
        test_mcp_server_annotates_paid_tools_in_list,
        test_build_road_segment_waits_for_executor_result,
        test_executor_actions_are_listed_and_dispatched,
        test_generated_bridge_matches_executor_action_specs,
        test_mcp_server_call_tool_blocks_paid_without_token,
        test_mcp_server_call_tool_strips_payment_token,
    ]
    failures = 0
    for t in tests:
        try:
            t()
        except AssertionError as e:
            failures += 1
            print(f"FAIL: {t.__name__}: {e}")
        except Exception as e:
            failures += 1
            print(f"ERROR: {t.__name__}: {type(e).__name__}: {e}")
    print(f"\n{len(tests) - failures}/{len(tests)} tests passed")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
