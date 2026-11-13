"""Tests for atlassian_cli.org."""

import json
from argparse import Namespace
from urllib.parse import parse_qsl, urlparse

import pytest

from atlassian_cli import org
from atlassian_cli.http import APIError
from atlassian_cli.output import set_json_mode

ORG_BASE = "https://api.atlassian.com/admin/v1/orgs/org-1"
EVENTS = f"{ORG_BASE}/events-stream"


@pytest.fixture(autouse=True)
def _patch_setup(monkeypatch, mock_session):
    monkeypatch.setattr("atlassian_cli.org.org_setup", lambda org_id=None: (mock_session, ORG_BASE))
    set_json_mode(False)


@pytest.fixture
def slept(monkeypatch):
    calls = []
    monkeypatch.setattr("atlassian_cli.http.time.sleep", calls.append)
    return calls


def _params(call):
    return dict(parse_qsl(urlparse(call.request.url).query))


class TestFetchEvents:
    def test_pages_by_cursor_keeping_the_window(self, mock_session, mocked_responses):
        mocked_responses.get(EVENTS, json={"data": [{"id": "1"}, {"id": "2"}], "meta": {"next": "c1"}})
        mocked_responses.get(EVENTS, json={"data": [{"id": "3"}], "meta": {"next": "c2"}})
        mocked_responses.get(EVENTS, json={"data": [], "meta": {}})
        events = org.fetch_events(mock_session, ORG_BASE, 1000, 2000)
        assert [e["id"] for e in events] == ["1", "2", "3"]
        params = [_params(c) for c in mocked_responses.calls]
        assert all(p["from"] == "1000" and p["to"] == "2000" for p in params)
        assert [p.get("cursor") for p in params] == [None, "c1", "c2"]

    def test_retries_429_with_the_same_request(self, mock_session, mocked_responses, slept):
        mocked_responses.get(EVENTS, json={"data": [{"id": "1"}], "meta": {"next": "c1"}})
        mocked_responses.get(EVENTS, status=429, headers={"Retry-After": "3"})
        mocked_responses.get(EVENTS, json={"data": [{"id": "2"}], "meta": {}})
        events = org.fetch_events(mock_session, ORG_BASE, 1000, 2000)
        assert [e["id"] for e in events] == ["1", "2"]
        params = [_params(c) for c in mocked_responses.calls]
        assert [p.get("cursor") for p in params] == [None, "c1", "c1"]
        assert all(p["from"] == "1000" and p["to"] == "2000" for p in params)
        assert len(slept) == 1 and 2.1 <= slept[0] <= 3.9

    def test_http_error_raises(self, mock_session, mocked_responses):
        mocked_responses.get(EVENTS, status=401, body="unauthorised")
        with pytest.raises(APIError):
            org.fetch_events(mock_session, ORG_BASE, 1000, 2000)


class TestFetchList:
    def test_follows_absolute_next_links(self, mock_session, mocked_responses):
        mocked_responses.get(f"{ORG_BASE}/users", json={"data": [{"account_id": "a"}], "links": {"next": "https://n.example/p2"}})
        mocked_responses.get("https://n.example/p2", json={"data": [{"account_id": "b"}], "links": {}})
        assert [u["account_id"] for u in org.fetch_list(mock_session, f"{ORG_BASE}/users")] == ["a", "b"]

    def test_follows_cursor_next_links(self, mock_session, mocked_responses):
        mocked_responses.get(f"{ORG_BASE}/event-actions", json={"data": [{"id": "x"}], "links": {"next": "abc"}})
        mocked_responses.get(f"{ORG_BASE}/event-actions", json={"data": [{"id": "y"}], "links": {}})
        assert [a["id"] for a in org.fetch_list(mock_session, f"{ORG_BASE}/event-actions")] == ["x", "y"]
        assert _params(mocked_responses.calls[1]) == {"cursor": "abc"}


class TestCommands:
    def test_events_writes_the_dump(self, mocked_responses, tmp_path):
        mocked_responses.get(EVENTS, json={"data": [{"id": "1"}], "meta": {}})
        dump = tmp_path / "events.json"
        org.cmd_events(Namespace(org_id="org-1", start_ms=1000, end_ms=2000, dump=str(dump)))
        assert json.loads(dump.read_text()) == {"total": 1, "events": [{"id": "1"}]}

    def test_users_writes_the_dump(self, mocked_responses, tmp_path):
        mocked_responses.get(f"{ORG_BASE}/users", json={"data": [{"account_id": "a", "last_active": "x"}], "links": {}})
        dump = tmp_path / "users.json"
        org.cmd_users(Namespace(org_id=None, dump=str(dump)))
        assert json.loads(dump.read_text())["users"] == [{"account_id": "a", "last_active": "x"}]

    def test_event_actions_writes_the_dump(self, mocked_responses, tmp_path):
        mocked_responses.get(f"{ORG_BASE}/event-actions", json={"data": [{"id": "x"}], "links": {}})
        dump = tmp_path / "actions.json"
        org.cmd_event_actions(Namespace(org_id=None, dump=str(dump)))
        assert json.loads(dump.read_text())["actions"] == [{"id": "x"}]

    def test_main_parses_the_window_and_org_id(self, monkeypatch):
        seen = []
        monkeypatch.setattr("atlassian_cli.update_check.check_for_update", lambda: None)
        monkeypatch.setattr("atlassian_cli.org.cmd_events", seen.append)
        monkeypatch.setattr("sys.argv", ["atlassian-org", "events", "--from", "1", "--to", "2",
                                         "--org-id", "org-9", "--dump", "f.json", "--json"])
        org.main()
        assert (seen[0].start_ms, seen[0].end_ms, seen[0].org_id, seen[0].dump) == (1, 2, "org-9", "f.json")
