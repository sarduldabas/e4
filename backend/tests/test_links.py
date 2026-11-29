"""Links of the brief: Confluence and Jira through their REST interfaces, sign-in pages named as such, links pasted into the description, transcripts."""
import json

import httpx
import pytest

from app.core.atlassian import AtlassianClient, NeedsSignIn
from app.core.connectors import looks_like_sign_in, urls_in
from app.core.ingest import parse_bytes


def _client(handler, **env):
    return AtlassianClient(env, transport=httpx.MockTransport(handler))


def test_links_are_recognised_by_product():
    a = AtlassianClient({})
    assert a.product("https://confluence.example.com/pages/viewpage.action?pageId=5") == "confluence"
    assert a.product("https://jira.example.com/browse/COE-12") == "jira"
    assert a.product("https://example.com/news") is None


def test_without_a_token_the_reader_says_what_to_do():
    with pytest.raises(NeedsSignIn) as e:
        _client(lambda r: httpx.Response(200, json={})).fetch("https://jira.example.com/browse/COE-1")
    assert "ATLASSIAN_TOKEN" in str(e.value) and "PDF" in str(e.value)


def test_a_confluence_page_and_its_children_are_read():
    seen = []

    def handler(req: httpx.Request):
        seen.append(req.url.path)
        assert req.headers["authorization"] == "Bearer T0K"
        if req.url.path.endswith("/child/page"):
            return httpx.Response(200, json={"results": [{"id": "8", "title": "Kind", "body": {"export_view": {"value": "<p>Child text</p>"}}}]})
        return httpx.Response(200, json={"id": "7", "title": "Entscheidung", "space": {"key": "COE"}, "version": {"when": "2026-10-01T10:00:00Z", "by": {"displayName": "A"}},
                                         "body": {"export_view": {"value": "<p>Option C empfohlen</p>"}}})

    name, data = _client(handler, ATLASSIAN_TOKEN="T0K").fetch("https://confluence.example.com/pages/viewpage.action?pageId=7")
    assert name.endswith(".html") and b"Option C empfohlen" in data and b"Child text" in data


def test_a_jira_issue_and_a_search_become_text():
    def handler(req: httpx.Request):
        if "/search" in req.url.path:
            return httpx.Response(200, json={"total": 1, "issues": [{"key": "COE-3", "fields": {"summary": "Ladepunkte", "status": {"name": "Open"}}}]})
        return httpx.Response(200, json={"key": "COE-2", "fields": {"summary": "Ausschreibung", "description": "Frist 15.11.", "status": {"name": "In Arbeit"},
                                                                    "comment": {"comments": [{"author": {"displayName": "B"}, "created": "2026-10-02", "body": "ok"}]}}})

    c = _client(handler, JIRA_TOKEN="x")
    name, data = c.fetch("https://jira.example.com/browse/COE-2")
    assert b"Ausschreibung" in data and b"Frist 15.11." in data and b"ok" in data
    name, data = c.fetch("https://jira.example.com/issues/?jql=project%3DCOE")
    assert b"COE-3" in data and b"Ladepunkte" in data


def test_a_rejected_token_is_reported_not_crashed():
    with pytest.raises(NeedsSignIn):
        _client(lambda r: httpx.Response(401), ATLASSIAN_TOKEN="bad").fetch("https://jira.example.com/browse/COE-1")


def test_sign_in_pages_are_recognised():
    assert looks_like_sign_in("https://login.microsoftonline.com/x", 200, "text/html", b"<html></html>")
    assert looks_like_sign_in("https://wiki.example.com/page", 403, "text/html", b"")
    assert looks_like_sign_in("https://wiki.example.com/page", 200, "text/html", b'<form><input type="password"></form>')
    assert not looks_like_sign_in("https://example.com/report.pdf", 200, "application/pdf", b"%PDF")
    assert not looks_like_sign_in("https://example.com/a", 200, "text/html", b"<p>" + b"word " * 600 + b'</p><input type="password">')


def test_links_in_the_description_are_found():
    assert urls_in("Siehe https://a.example.com/x, und (https://b.example.com/y). https://a.example.com/x") == ["https://a.example.com/x", "https://b.example.com/y"]


def test_meeting_transcripts_keep_words_and_speakers():
    vtt = b"WEBVTT\n\n1\n00:00:01.000 --> 00:00:04.000\n<v Anna>Wir nehmen Option C.</v>\n\n2\n00:00:05.000 --> 00:00:08.000\n<v Ben>Start im Januar.</v>\n"
    p = parse_bytes("meeting.vtt", vtt)
    text = " ".join(c.text for c in p.chunks)
    assert "Anna: Wir nehmen Option C." in text and "Ben: Start im Januar." in text and "-->" not in text
