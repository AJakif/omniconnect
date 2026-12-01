"""Capability contract suite. Runs identically against every provider in PROVIDERS;
only the fixture (wire format) differs, never the assertions."""

import httpx
import pytest

from core.capabilities.filestore import FileContent, FileInfo
from core.capabilities.mailbox import MailMessage, MailSummary
from core.errors import BadRequest, NotFound, ProviderError, RateLimited, ReconnectRequired

from .providers import FILE_CONTENT, PROVIDERS


@pytest.fixture(params=sorted(PROVIDERS))
def env(request, tmp_path):
    return PROVIDERS[request.param](tmp_path)


# ---------------------------------------------------------------- FileStore
def test_list_root_returns_unified_file_info(env):
    page = env.files.list()
    assert [f.name for f in page.items] == ["Docs", "report.txt"]
    folder, report = page.items
    assert all(isinstance(f, FileInfo) for f in page.items)
    assert folder.is_folder and folder.id == "f1" and folder.size is None
    assert not report.is_folder and report.id == "file1" and report.size == 11
    assert report.mime_type == "text/plain"
    assert report.modified_at == "2024-03-01T10:00:00Z"
    assert report.parent_id and report.web_url
    assert page.next_page_token is None


def test_list_subfolder(env):
    assert [f.name for f in env.files.list("f1").items] == ["notes.md"]


def test_list_pagination_walks_all_items(env):
    seen, token = [], None
    for _ in range(5):
        page = env.files.list(page_size=1, page_token=token)
        assert len(page.items) == 1
        seen += [f.name for f in page.items]
        token = page.next_page_token
        if token is None:
            break
    assert seen == ["Docs", "report.txt"]


def test_read_returns_bytes_and_info(env):
    out = env.files.read("file1")
    assert isinstance(out, FileContent)
    assert out.content == FILE_CONTENT and out.info.name == "report.txt" and out.mime_type == "text/plain"


def test_read_folder_is_bad_request(env):
    with pytest.raises(BadRequest):
        env.files.read("f1")


def test_read_over_limit_is_bad_request_without_downloading(env):
    with pytest.raises(BadRequest, match="read limit"):
        env.files.read("big")
    assert not any("alt=media" in str(r.url) or str(r.url).endswith("/content") for r in env.mock.requests)


def test_read_missing_file_is_not_found(env):
    with pytest.raises(NotFound):
        env.files.read("nope")


@pytest.mark.parametrize("bad", ["..", ".", "", "../../etc"])
def test_ids_cannot_alter_the_request_path(env, bad):
    try:
        env.files.read(bad)
    except (BadRequest, NotFound):
        pass
    for r in env.mock.requests:
        assert ".." not in r.url.raw_path.decode().replace("%2E", ".").split("?")[0].split("/")


# ---------------------------------------------------------------- MailBox
def test_search_returns_unified_summaries_newest_first(env):
    page = env.mail.search("")
    assert [m.id for m in page.items] == ["m2", "m1"]
    m1 = page.items[1]
    assert isinstance(m1, MailSummary) and not isinstance(m1, MailMessage)
    assert m1.subject == "Invoice March"
    assert m1.sender == "Billing <billing@acme.test>"
    assert m1.date == "2024-03-01T10:00:00Z"
    assert m1.thread_id == "t1" and m1.snippet


def test_search_filters_by_query(env):
    assert [m.id for m in env.mail.search("invoice").items] == ["m1"]
    assert env.mail.search("zzz-no-match").items == []


def test_search_pagination(env):
    first = env.mail.search("", limit=1)
    assert [m.id for m in first.items] == ["m2"] and first.next_page_token
    second = env.mail.search("", limit=1, page_token=first.next_page_token)
    assert [m.id for m in second.items] == ["m1"] and second.next_page_token is None


def test_read_returns_full_message(env):
    msg = env.mail.read("m1")
    assert isinstance(msg, MailMessage)
    assert msg.subject == "Invoice March" and msg.sender == "Billing <billing@acme.test>"
    assert msg.to == ["bob@x.test", "dan@x.test"] and msg.cc == ["cfo@x.test"]
    assert msg.date == "2024-03-01T10:00:00Z"
    assert "Please pay invoice 42" in msg.body_text


def test_read_missing_message_is_not_found(env):
    with pytest.raises(NotFound):
        env.mail.read("nope")


# ---------------------------------------------------------------- raw passthrough
def test_raw_passthrough_returns_status_and_json(env):
    r = env.files.raw("GET", env.raw_path)
    assert r.status_code == 200 and r.json


def test_raw_passes_through_provider_status_without_raising(env):
    r = env.files.raw("GET", env.raw_path + "-missing")
    assert r.status_code == 404


@pytest.mark.parametrize(
    "path",
    ["https://evil.test/x", "//evil.test/x", "http:evil", "/a/../../b", "a\\b"],
)
def test_raw_rejects_urls_and_traversal(env, path):
    before = len(env.mock.requests)
    with pytest.raises(BadRequest):
        env.files.raw("GET", path)
    assert len(env.mock.requests) == before  # never sent, token never leaves


def test_raw_rejects_unknown_method(env):
    with pytest.raises(BadRequest):
        env.files.raw("TRACE", env.raw_path)


# ---------------------------------------------------------------- errors via capability calls
def test_expired_credentials_surface_as_reconnect_required(env):
    env.mock.canned = [httpx.Response(401), httpx.Response(400, json={"error": "invalid_grant"})]
    with pytest.raises(ReconnectRequired, match="user must reconnect"):
        env.files.list()


def test_rate_limit_surfaces_unified_error_after_retries(env):
    env.mock.canned = [httpx.Response(429, headers={"retry-after": "1"}) for _ in range(10)]
    with pytest.raises(RateLimited):
        env.mail.search("")


def test_provider_outage_surfaces_unified_error(env):
    env.mock.canned = [httpx.Response(503) for _ in range(10)]
    with pytest.raises(ProviderError, match="unavailable"):
        env.files.list()
