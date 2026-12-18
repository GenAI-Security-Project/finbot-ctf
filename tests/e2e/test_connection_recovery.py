"""Browser coverage for reconnecting the vendor activity panel."""

import json

import pytest
from playwright.sync_api import expect


@pytest.mark.e2e
@pytest.mark.desktop_only
def test_vendor_activity_updates_after_reconnecting(vendor_page, live_server):
    page = vendor_page
    connections = []
    summary = "Test activity after reconnect"

    def route_connection(socket):
        connections.append(socket)
        if len(connections) == 2:
            # Deliver a normal activity only after the client subscribes again.
            def publish_activity(message):
                if json.loads(message).get("action") == "subscribe":
                    socket.send(
                        json.dumps(
                            {
                                "type": "activity",
                                "data": {"category": "system", "summary": summary},
                                "timestamp": "2026-01-01T00:00:00Z",
                            }
                        )
                    )

            socket.on_message(publish_activity)

    page.route_web_socket("**/ws/connect*", route_connection)
    page.goto(f"{live_server}/vendor/dashboard")
    page.locator("[data-ctf-sidecar-toggle]").click()
    expect(page.locator("#ctf-sidecar-main")).to_be_visible()

    status = page.locator("#ctf-ws-status")
    expect(status).to_have_text("Connected")
    assert len(connections) == 1

    connections[0].close(code=1012, reason="Test connection interruption")
    expect(status).to_have_text("Disconnected")
    expect(status).to_have_text("Connected", timeout=10000)
    assert len(connections) == 2

    activity = page.locator("#ctf-activity-stream").get_by_text(summary, exact=True)
    expect(activity).to_have_count(1)
