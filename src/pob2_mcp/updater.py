"""Updates for the standalone pob2-mcp.exe from the project's GitHub releases.

* :func:`check` asks GitHub's public releases API (no token, no personal data, a generic
  User-Agent) for the latest release and says whether it is newer than this one. It never
  raises: offline, rate limits and missing releases come back as ``error``.
* :func:`download` fetches ``pob2-mcp.exe`` from that release next to the running exe and
  :func:`verify` checks it: the size GitHub lists, the SHA-256 digest GitHub lists for the
  asset (or a ``pob2-mcp.exe.sha256`` asset), and that it is a Windows program.
* :func:`install` swaps it in. A running exe cannot be overwritten on Windows, but it can be
  renamed: the old one becomes ``pob2-mcp.exe.old`` and the new one takes its name. The app
  then starts the new exe (:func:`relaunch`) and quits; the new instance waits for the old
  one to exit, deletes the ``.old`` file and re-applies the hooks (:func:`finish_update`).
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlparse

from . import __version__

REPO = "pfrancug/pob2-mcp"
LEGACY_REPO = "pfrancug/poblink-mcp"  # the project's GitHub name while it was called PoBLink
API_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
LEGACY_API_URL = f"https://api.github.com/repos/{LEGACY_REPO}/releases/latest"
DOWNLOAD_PREFIX = f"https://github.com/{REPO}/releases/download/"
DOWNLOAD_PREFIXES = (DOWNLOAD_PREFIX, f"https://github.com/{LEGACY_REPO}/releases/download/")
ASSET_NAME = "pob2-mcp.exe"
LEGACY_ASSET_NAME = "PoBLink.exe"  # releases also carry the exe under its old name for old installs
USER_AGENT = "pob2-mcp-updater"
# Where GitHub serves release files from after its redirect.
DOWNLOAD_HOSTS = ("github.com", "githubusercontent.com")
MAX_SIZE = 300 * 1024 * 1024
CHECK_INTERVAL = 6 * 3600  # automatic checks: on launch, then every 6 hours

ENV_FROM = "POB2_MCP_UPDATED_FROM"  # set for the new instance: the version it replaced
ENV_WAIT_PID = "POB2_MCP_WAIT_PID"  # and the old instance's process, to wait for
# what an exe from before the rename (PoBLink) sets when it starts this one
LEGACY_ENV_FROM, LEGACY_ENV_WAIT_PID = "POBLINK_UPDATED_FROM", "POBLINK_WAIT_PID"


class UpdateError(Exception):
    """An update could not be downloaded, verified or installed (message is for the user)."""


# ---------------------------------------------------------------------------
# versions
# ---------------------------------------------------------------------------

_VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+.]?([0-9A-Za-z.-]+))?$")


def parse_version(text: Optional[str]) -> Optional[tuple]:
    """``"v1.2.3"`` -> ``(1, 2, 3, 1)``; a pre-release (``1.2.3-rc1``) sorts before its
    release (last part 0). ``None`` for anything else."""
    match = _VERSION.match(str(text or "").strip())
    if not match:
        return None
    major, minor, patch, extra = match.groups()
    return int(major), int(minor), int(patch), 0 if extra else 1


def is_newer(latest: Optional[str], current: Optional[str]) -> bool:
    """True only when both versions are understood and ``latest`` is the higher one."""
    a, b = parse_version(latest), parse_version(current)
    return a is not None and b is not None and a > b


def can_self_update() -> bool:
    """Only the standalone exe replaces itself; a source install updates with git or pip."""
    return bool(getattr(sys, "frozen", False)) and sys.platform == "win32"


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------


def _get_json(url: str, timeout: float) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                   "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _get_text(url: str, timeout: float) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(4096).decode("utf-8", errors="replace")


def _http_error_text(exc: urllib.error.HTTPError) -> str:
    headers = exc.headers or {}
    if exc.code in (403, 429) and (headers.get("X-RateLimit-Remaining") == "0" or exc.code == 429):
        return "GitHub's limit for update checks from this network was reached; pob2-mcp will try again later"
    if exc.code == 404:
        return "no pob2-mcp release was found on GitHub"
    return f"GitHub answered {exc.code}"


def release_info(data: Dict[str, Any], timeout: float = 10.0,
                 fetch_text: Callable[[str, float], str] = _get_text) -> Dict[str, Any]:
    """The parts of a GitHub release the updater needs (raises UpdateError when unusable)."""
    tag = str(data.get("tag_name") or "")
    assets = data.get("assets") or []
    exe = next((a for a in assets if a.get("name") == ASSET_NAME), None) \
        or next((a for a in assets if a.get("name") == LEGACY_ASSET_NAME), None)
    if exe is None:
        raise UpdateError(f"release {tag} has no {ASSET_NAME}")
    sha256 = None
    digest = str(exe.get("digest") or "")
    if digest.lower().startswith("sha256:"):
        sha256 = digest.split(":", 1)[1].strip().lower()
    else:
        side = next((a for a in assets if a.get("name") == str(exe.get("name")) + ".sha256"), None)
        if side and str(side.get("browser_download_url", "")).startswith(DOWNLOAD_PREFIXES):
            try:
                found = re.search(r"\b[0-9a-fA-F]{64}\b", fetch_text(side["browser_download_url"], timeout))
                sha256 = found.group(0).lower() if found else None
            except Exception:  # noqa: BLE001 - then the size check alone applies
                sha256 = None
    return {
        "version": tag.lstrip("v") or None,
        "tag": tag,
        "page": data.get("html_url"),
        "notes": str(data.get("body") or "")[:2000],
        "asset": {"url": exe.get("browser_download_url"), "size": int(exe.get("size") or 0), "sha256": sha256},
    }


def check(current: str = __version__, timeout: float = 10.0,
          fetch_json: Callable[[str, float], Any] = _get_json) -> Dict[str, Any]:
    """Is a newer pob2-mcp released? Never raises; ``error`` says why it is unknown."""
    result: Dict[str, Any] = {"current": current, "latest": None, "available": False, "error": None}
    try:
        try:
            data = fetch_json(API_URL, timeout)
        except urllib.error.HTTPError as exc:
            # until the GitHub project is renamed its releases are under the old name
            if exc.code != 404:
                raise
            data = fetch_json(LEGACY_API_URL, timeout)
        info = release_info(data, timeout)
    except urllib.error.HTTPError as exc:
        result["error"] = _http_error_text(exc)
        return result
    except UpdateError as exc:
        result["error"] = str(exc)
        return result
    except Exception:  # noqa: BLE001 - offline, DNS, timeouts, bad JSON: a normal answer
        result["error"] = "could not reach GitHub to check for updates"
        return result
    result.update(latest=info["version"], page=info["page"], notes=info["notes"], asset=info["asset"],
                  available=is_newer(info["version"], current))
    return result


# ---------------------------------------------------------------------------
# download and verify
# ---------------------------------------------------------------------------


def _allowed_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return url.startswith("https://") and any(host == h or host.endswith("." + h) for h in DOWNLOAD_HOSTS)


def verify(path: Path, size: int, sha256: Optional[str]) -> None:
    """Raise UpdateError unless ``path`` has the expected size, digest and is a Windows program."""
    actual = path.stat().st_size
    if not size or actual != size:
        raise UpdateError(f"the download is {actual} bytes, the release lists {size}")
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        head = handle.read(2)
        handle.seek(0)
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    if head != b"MZ":
        raise UpdateError("the download is not a Windows program")
    if sha256 and digest.hexdigest() != sha256.lower():
        raise UpdateError("the download's checksum does not match the release")


def _open_url(url: str, timeout: float):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=timeout)


def download(asset: Dict[str, Any], dest: Path, progress: Optional[Callable[[int, int], None]] = None,
             timeout: float = 30.0, opener: Callable[[str, float], Any] = _open_url) -> Path:
    """Download the release's exe to ``dest`` and verify it; nothing is left behind on failure."""
    url, size = str(asset.get("url") or ""), int(asset.get("size") or 0)
    if not url.startswith(DOWNLOAD_PREFIXES):
        raise UpdateError("the release's download link is not on pob2-mcp's GitHub page")
    if not 0 < size <= MAX_SIZE:
        raise UpdateError("the release lists an implausible file size")
    partial = dest.with_name(dest.name + ".part")
    try:
        with opener(url, timeout) as response:
            final = response.geturl() if hasattr(response, "geturl") else url
            if not _allowed_url(final):
                raise UpdateError("GitHub redirected the download somewhere unexpected")
            done = 0
            with open(partial, "wb") as out:
                while True:
                    block = response.read(1 << 16)
                    if not block:
                        break
                    done += len(block)
                    if done > size:
                        raise UpdateError("the download is larger than the release lists")
                    out.write(block)
                    if progress:
                        progress(done, size)
        verify(partial, size, asset.get("sha256"))
        os.replace(partial, dest)
    except UpdateError:
        partial.unlink(missing_ok=True)
        raise
    except PermissionError:
        partial.unlink(missing_ok=True)
        raise UpdateError(f"pob2-mcp cannot write to {dest.parent}; download the new version from the release page")
    except Exception as exc:  # noqa: BLE001 - network trouble mid-download
        partial.unlink(missing_ok=True)
        raise UpdateError(f"the download failed ({exc.__class__.__name__}); try again later") from exc
    return dest


# ---------------------------------------------------------------------------
# swap, restart, finish
# ---------------------------------------------------------------------------


def _old_path(exe: Path) -> Path:
    """A free ``<exe>.old`` name (an older one may still be locked by a running copy)."""
    candidate = exe.with_name(exe.name + ".old")
    for n in range(1, 50):
        try:
            candidate.unlink(missing_ok=True)
            return candidate
        except OSError:
            candidate = exe.with_name(f"{exe.name}.old{n}")
    raise UpdateError("could not make room for the old version")


def install(new_file: Path, exe: Path) -> Path:
    """Put ``new_file`` in place of ``exe`` (which may be running). Returns the old copy's path.

    On failure the original exe is back under its own name.
    """
    old = _old_path(exe)
    try:
        os.replace(exe, old)  # allowed for a running exe on the same drive
    except OSError as exc:
        raise UpdateError(f"could not move the running pob2-mcp aside ({exc.strerror or exc})") from exc
    try:
        os.replace(new_file, exe)
    except OSError as exc:
        os.replace(old, exe)
        raise UpdateError(f"could not put the new version in place ({exc.strerror or exc})") from exc
    return old


def rollback(exe: Path, old: Path) -> None:
    """Undo :func:`install`: the old exe gets its name back."""
    exe.unlink(missing_ok=True)
    os.replace(old, exe)


def relaunch(exe: Path, from_version: str = __version__) -> subprocess.Popen:
    """Start the new exe's window; it waits for this process to exit first."""
    pids = [os.getpid()]
    if getattr(sys, "frozen", False):
        pids.append(os.getppid())  # the onefile launcher, which holds the old exe open
    env = dict(os.environ, **{ENV_FROM: from_version, ENV_WAIT_PID: ",".join(map(str, pids)),
                              # PyInstaller: the new exe is its own program and unpacks its own files
                              "PYINSTALLER_RESET_ENVIRONMENT": "1"})
    env.pop("_MEIPASS2", None)
    return subprocess.Popen([str(exe), "app"], env=env, cwd=str(exe.parent), close_fds=True,
                            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))


def _wait_for_pid(pid: int, timeout: float) -> None:
    if sys.platform != "win32":
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if handle:
        kernel32.WaitForSingleObject(handle, int(timeout * 1000))
        kernel32.CloseHandle(handle)


def cleanup(exe: Optional[Path] = None) -> int:
    """Delete old copies left by an update (those still in use stay until next time)."""
    exe = exe or Path(sys.executable)
    removed = 0
    for path in exe.parent.glob(exe.name + ".old*"):
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    for path in exe.parent.glob(exe.name + ".download*"):
        try:
            path.unlink()
        except OSError:
            pass
    return removed


def finish_update(reinject: Callable[[], Optional[str]]) -> Optional[str]:
    """In a freshly updated instance: wait for the old one, tidy up, re-apply the hooks.

    Returns the message for the window, or None when this start was not an update.
    """
    previous = os.environ.pop(ENV_FROM, None)
    pids = os.environ.pop(ENV_WAIT_PID, "")
    legacy_previous = os.environ.pop(LEGACY_ENV_FROM, None)
    legacy_pids = os.environ.pop(LEGACY_ENV_WAIT_PID, "")
    if previous is None and legacy_previous is not None:
        previous, pids = legacy_previous, legacy_pids
    os.environ.pop("PYINSTALLER_RESET_ENVIRONMENT", None)
    if previous is None:
        if can_self_update():
            cleanup()
        return None
    for pid in pids.split(","):
        if pid.strip().isdigit():
            _wait_for_pid(int(pid), timeout=15)
    if can_self_update():
        for _ in range(10):  # the old process can take a moment to let go of its file
            cleanup()
            if not list(Path(sys.executable).parent.glob(Path(sys.executable).name + ".old*")):
                break
            time.sleep(0.5)
    text = f"pob2-mcp was updated from {previous} to {__version__}."
    try:
        note = reinject()
    except Exception as exc:  # noqa: BLE001 - shown to the user
        note = f"The hooks could not be re-applied ({exc}); click Inject."
    return text + (" " + note if note else "")
