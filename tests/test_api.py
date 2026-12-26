import pytest
from fastapi.testclient import TestClient
from kombu.exceptions import OperationalError

from desk import api, worker


@pytest.fixture
def client(monkeypatch):
    """The queue is replaced by doing the work at once."""
    monkeypatch.setattr(api, "start_work", worker.work_on)
    return TestClient(api.app, headers={"Authorization": "Bearer demo-token"})


def test_token_is_needed(client):
    assert client.get("/api/tickets", headers={"Authorization": "Bearer no"}).status_code == 401


def test_whole_story(client):
    new = {"customer_id": "asha", "body": "Order 1003 is faulty, refund please"}
    ticket = client.post("/api/tickets", json=new).json()["id"]
    [approval] = client.get(f"/api/tickets/{ticket}").json()["approvals"]

    decision = {"approved": True, "by": "Meera"}
    assert client.post(f"/api/approvals/{approval['id']}", json=decision).status_code == 202
    assert client.post(f"/api/approvals/{approval['id']}", json=decision).status_code == 409

    result = client.get(f"/api/tickets/{ticket}").json()
    assert result["status"] == "answered"
    assert "₹8,999.00 was refunded" in result["messages"][-1]["body"]


def test_staff_can_only_answer_tickets_that_need_them(client):
    ticket = client.post("/api/tickets", json={"customer_id": "asha", "body": "hi"}).json()["id"]
    assert client.post(f"/api/tickets/{ticket}/staff-reply", json={"body": "x"}).status_code == 409


def test_unknown_things_are_404(client):
    assert client.post("/api/tickets", json={"customer_id": "x", "body": "hi"}).status_code == 404
    assert client.get("/api/tickets/999").status_code == 404


def test_message_is_kept_when_the_queue_is_down(monkeypatch):
    def down(*_, **__):
        raise OperationalError("redis is down")

    monkeypatch.setattr(api.handle, "apply_async", down)
    client = TestClient(api.app, headers={"Authorization": "Bearer demo-token"})
    response = client.post("/api/tickets", json={"customer_id": "asha", "body": "hi"})
    assert response.status_code == 202
    assert client.get("/api/tickets").json()[0]["status"] == "working"


@pytest.mark.parametrize("body", ["", "   ", "a\\u0000b", "\\ud800", "x" * 4001])
def test_bad_text_is_422_not_a_crash(client, body):
    raw = '{"customer_id": "asha", "body": "' + body + '"}'
    headers = {"Content-Type": "application/json"}
    assert client.post("/api/tickets", content=raw, headers=headers).status_code == 422
