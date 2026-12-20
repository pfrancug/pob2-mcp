"""The pob2-mcp.exe updater: version comparison, the release check, download, verify and swap.

No test talks to GitHub: the network calls are replaced with fakes.
"""

from __future__ import annotations

import hashlib
import io
import urllib.error
from email.message import Message

import pytest

from pob2_mcp import updater

EXE = b"MZ" + b"\x90" * 5000
SHA = hashlib.sha256(EXE).hexdigest()
URL = updater.DOWNLOAD_PREFIX + "v9.9.9/pob2-mcp.exe"


def release(tag="v9.9.9", digest=f"sha256:{SHA}", size=len(EXE), extra=()):
    asset = {"name": "pob2-mcp.exe", "size": size, "browser_download_url": URL}
    if digest:
        asset["digest"] = digest
    return {"tag_name": tag, "html_url": "https://github.com/x/releases/tag/" + tag, "body": "notes",
            "assets": [asset, *extra]}


# -- versions -------------------------------------------------------------


@pytest.mark.parametrize("latest,current,expected", [
    ("v0.4.0", "0.3.0", True),
    ("0.3.1", "0.3.0", True),
    ("1.0.0", "0.99.99", True),
    ("0.10.0", "0.9.0", True),  # numeric, not text, comparison
    ("v0.3.0", "0.3.0", False),
    ("0.2.9", "0.3.0", False),
    ("1.0.0-rc1", "1.0.0", False),  # a pre-release is older than its release
    ("1.0.0", "1.0.0-rc1", True),
    ("nightly", "0.3.0", False),  # not understood: never offered
    ("0.4.0", "dev", False),
    (None, "0.3.0", False),
])
def test_is_newer(latest, current, expected):
    assert updater.is_newer(latest, current) is expected


def test_parse_version():
    assert updater.parse_version("v1.2.3") == (1, 2, 3, 1)
    assert updater.parse_version(" 1.2.3 ") == (1, 2, 3, 1)
    assert updater.parse_version("1.2") is None


# -- check ----------------------------------------------------------------


def test_check_finds_newer_release_with_digest():
    result = updater.check("0.3.0", fetch_json=lambda url, timeout: release())
    assert result["available"] is True and result["latest"] == "9.9.9" and result["error"] is None
    assert result["asset"] == {"url": URL, "size": len(EXE), "sha256": SHA}


def test_check_same_version_is_not_available():
    result = updater.check("9.9.9", fetch_json=lambda url, timeout: release())
    assert result["available"] is False and result["error"] is None


def test_check_reads_sha256_asset_when_no_digest(monkeypatch):
    side = {"name": "pob2-mcp.exe.sha256", "browser_download_url": URL + ".sha256"}
    data = release(digest=None, extra=[side])
    info = updater.release_info(data, fetch_text=lambda url, timeout: f"{SHA}  pob2-mcp.exe\n")
    assert info["asset"]["sha256"] == SHA


def test_check_without_any_checksum_still_offers_size_check():
    info = updater.release_info(release(digest=None))
    assert info["asset"]["sha256"] is None and info["asset"]["size"] == len(EXE)


def test_check_release_without_exe():
    data = release()
    data["assets"] = []
    result = updater.check("0.3.0", fetch_json=lambda url, timeout: data)
    assert result["available"] is False and "no pob2-mcp.exe" in result["error"]


def _http_error(code, remaining=None):
    headers = Message()
    if remaining is not None:
        headers["X-RateLimit-Remaining"] = remaining
    return urllib.error.HTTPError(updater.API_URL, code, "x", headers, io.BytesIO())


@pytest.mark.parametrize("exc,words", [
    (_http_error(403, "0"), "limit"),
    (_http_error(429), "limit"),
    (_http_error(404), "no pob2-mcp release"),
    (urllib.error.URLError("offline"), "could not reach GitHub"),
    (TimeoutError(), "could not reach GitHub"),
])
def test_check_failures_are_quiet(exc, words):
    def fail(url, timeout):
        raise exc
    result = updater.check("0.3.0", fetch_json=fail)
    assert result["available"] is False and words in result["error"]


def test_check_sends_no_token_and_a_generic_agent(monkeypatch):
    seen = {}

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(request, timeout):
        seen["url"] = request.full_url
        seen["headers"] = {k.lower(): v for k, v in request.header_items()}
        return Response(b'{"tag_name": "v0.0.1", "assets": []}')

    monkeypatch.setattr(updater.urllib.request, "urlopen", urlopen)
    updater.check("0.3.0")
    assert seen["url"] == "https://api.github.com/repos/pfrancug/pob2-mcp/releases/latest"
    assert seen["headers"]["user-agent"] == "pob2-mcp-updater"
    assert "authorization" not in seen["headers"]


# -- download and verify --------------------------------------------------


class FakeResponse(io.BytesIO):
    def __init__(self, data, final_url="https://objects.githubusercontent.com/abc"):
        super().__init__(data)
        self.final_url = final_url

    def geturl(self):
        return self.final_url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def asset(size=len(EXE), sha256=SHA, url=URL):
    return {"url": url, "size": size, "sha256": sha256}


def test_download_verifies_and_moves_into_place(tmp_path):
    progress = []
    dest = tmp_path / "pob2-mcp.exe.download"
    updater.download(asset(), dest, progress=lambda d, t: progress.append((d, t)),
                     opener=lambda url, timeout: FakeResponse(EXE))
    assert dest.read_bytes() == EXE
    assert progress[-1] == (len(EXE), len(EXE))
    assert list(tmp_path.iterdir()) == [dest]


@pytest.mark.parametrize("data,meta,words", [
    (EXE[:-1], {}, "bytes"),  # truncated
    (b"MZ" + b"\x00" * (len(EXE) - 2), {}, "checksum"),  # tampered
    (b"PK" + EXE[2:], {"sha256": None}, "not a Windows program"),
    (EXE + b"x", {}, "larger"),
])
def test_download_rejects_bad_files_and_leaves_nothing(tmp_path, data, meta, words):
    dest = tmp_path / "pob2-mcp.exe.download"
    with pytest.raises(updater.UpdateError, match=words):
        updater.download({**asset(), **meta}, dest, opener=lambda url, timeout: FakeResponse(data))
    assert list(tmp_path.iterdir()) == []


def test_download_refuses_foreign_links_and_redirects(tmp_path):
    dest = tmp_path / "x"
    with pytest.raises(updater.UpdateError, match="not on pob2-mcp"):
        updater.download(asset(url="https://evil.example/pob2-mcp.exe"), dest,
                         opener=lambda url, timeout: FakeResponse(EXE))
    with pytest.raises(updater.UpdateError, match="redirected"):
        updater.download(asset(), dest, opener=lambda url, timeout: FakeResponse(EXE, "https://evil.example/x"))
    assert list(tmp_path.iterdir()) == []


def test_download_network_failure(tmp_path):
    def opener(url, timeout):
        raise urllib.error.URLError("offline")
    with pytest.raises(updater.UpdateError, match="download failed"):
        updater.download(asset(), tmp_path / "x", opener=opener)


def test_verify_size_only_when_no_checksum(tmp_path):
    path = tmp_path / "f"
    path.write_bytes(EXE)
    updater.verify(path, len(EXE), None)
    with pytest.raises(updater.UpdateError):
        updater.verify(path, len(EXE) + 1, None)


# -- swap -----------------------------------------------------------------


def test_install_swaps_and_rollback_restores(tmp_path):
    exe = tmp_path / "pob2-mcp.exe"
    exe.write_bytes(b"old")
    new = tmp_path / "pob2-mcp.exe.download"
    new.write_bytes(b"new")
    old = updater.install(new, exe)
    assert exe.read_bytes() == b"new" and old.read_bytes() == b"old" and not new.exists()
    updater.rollback(exe, old)
    assert exe.read_bytes() == b"old" and not old.exists()


def test_install_failure_keeps_the_original(tmp_path):
    exe = tmp_path / "pob2-mcp.exe"
    exe.write_bytes(b"old")
    with pytest.raises(updater.UpdateError):
        updater.install(tmp_path / "missing", exe)
    assert exe.read_bytes() == b"old"
    assert [p.name for p in tmp_path.iterdir()] == ["pob2-mcp.exe"]


def test_cleanup_removes_old_copies(tmp_path):
    exe = tmp_path / "pob2-mcp.exe"
    exe.write_bytes(b"x")
    (tmp_path / "pob2-mcp.exe.old").write_bytes(b"x")
    (tmp_path / "pob2-mcp.exe.old1").write_bytes(b"x")
    (tmp_path / "pob2-mcp.exe.download.part").write_bytes(b"x")
    (tmp_path / "keep.txt").write_bytes(b"x")
    assert updater.cleanup(exe) == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == ["keep.txt", "pob2-mcp.exe"]


def test_finish_update_reports_and_reinjects(monkeypatch):
    monkeypatch.setenv(updater.ENV_FROM, "0.3.0")
    monkeypatch.setenv(updater.ENV_WAIT_PID, "")
    monkeypatch.setattr(updater, "can_self_update", lambda: False)
    text = updater.finish_update(lambda: "Hooks are in place.")
    assert text.startswith("pob2-mcp was updated from 0.3.0 to ") and text.endswith("Hooks are in place.")
    assert updater.finish_update(lambda: "x") is None  # the variables were consumed


def test_check_falls_back_to_the_old_project_name_and_asset():
    legacy_url = updater.DOWNLOAD_PREFIXES[1] + "v9.9.9/PoBLink.exe"
    asked = []

    def fetch(url, timeout):
        asked.append(url)
        if url == updater.API_URL:
            raise urllib.error.HTTPError(url, 404, "x", Message(), io.BytesIO())
        data = release()
        data["assets"][0].update(name="PoBLink.exe", browser_download_url=legacy_url)
        return data
    result = updater.check("0.3.0", fetch_json=fetch)
    assert asked == [updater.API_URL, updater.LEGACY_API_URL]
    assert result["available"] and result["asset"]["url"] == legacy_url


def test_finish_update_after_an_exe_from_before_the_rename(monkeypatch):
    monkeypatch.delenv(updater.ENV_FROM, raising=False)
    monkeypatch.setenv(updater.LEGACY_ENV_FROM, "0.7.0")
    monkeypatch.setenv(updater.LEGACY_ENV_WAIT_PID, "")
    monkeypatch.setattr(updater, "can_self_update", lambda: False)
    assert updater.finish_update(lambda: "ok").startswith("pob2-mcp was updated from 0.7.0 to ")
