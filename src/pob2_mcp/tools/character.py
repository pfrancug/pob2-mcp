"""Character tools: log in to the Path of Exile API and import a character, through PoB's Import tab."""

from __future__ import annotations

from typing import Any, Dict

from .. import undo
from ..live import LiveSession
from . import common
from .common import mcp


def _wait_import_tab(done, timeout: float = 45.0) -> Dict[str, Any]:
    """Poll PoB's Import tab until done(status) is true; PoB works in the background."""
    import time

    deadline = time.monotonic() + timeout
    status = common._request("char_status")
    while not done(status):
        if time.monotonic() > deadline:
            raise RuntimeError(f"Path of Building did not finish in time: {status.get('status')}")
        time.sleep(0.4)
        status = common._request("char_status")
    return status


def _wait_out_rate_limit(status: Dict[str, Any]) -> bool:
    """The game's API limits how often PoB may ask; PoB says how long to wait."""
    import re
    import time

    match = re.search(r"try again in (\d+) seconds", str(status.get("status") or ""))
    if not match:
        return False
    time.sleep(min(int(match.group(1)), 60) + 1)
    return True


_LOGIN_NEEDED = ("not logged in to the Path of Exile API: call character_login, let the user log in on "
                 "pathofexile.com in the browser, then try again")


def _character_list() -> Dict[str, Any]:
    status = common._request("char_status")
    if not status["logged_in"]:
        raise RuntimeError(_LOGIN_NEEDED)
    for _attempt in range(3):
        if status["mode"] == "SELECTCHAR":
            break
        # PoB renews a saved login that ran out while it asks for the list, and drops it when it cannot
        common._request("char_list")
        status = _wait_import_tab(lambda st: not st["busy"])
        if not status["logged_in"]:
            raise RuntimeError("the saved login to the Path of Exile API has run out and PoB could not renew it. "
                               + _LOGIN_NEEDED)
        _wait_out_rate_limit(status)
    if status["mode"] != "SELECTCHAR":
        raise RuntimeError(f"Path of Building could not get the character list: {status.get('status')}")
    return status


@mcp.tool()
def character_login() -> Dict[str, Any]:
    """Log Path of Building in to the Path of Exile API (needed once for character import;
    PoB keeps the login). Opens pathofexile.com in the user's browser: the user must log
    in there and allow Path of Building, within about a minute. Then call list_characters.
    A login PoB still has is tried first; when it has run out, the page opens too."""
    def run() -> Dict[str, Any]:
        answer = common._request("char_login")
        if not answer.get("logged_in"):
            return answer
        try:
            _character_list()
        except RuntimeError:
            if common._request("char_status")["logged_in"]:
                raise  # the login is fine, something else failed
            return common._request("char_login")
        return answer
    return common._safe(run)


@mcp.tool()
def list_characters() -> Dict[str, Any]:
    """The characters on the logged-in Path of Exile account (name, class, level, league),
    fetched by Path of Building's Import tab."""
    def run() -> Dict[str, Any]:
        status = _character_list()
        return {"characters": status.get("characters", []), "status": status.get("status")}
    return common._safe(run)


@mcp.tool()
def import_character(name: str, tree: bool = True, items: bool = True, new_build: bool = True,
                     save_as: str = "", delete_jewels: bool = True, delete_skills: bool = True,
                     delete_equipment: bool = True, ignore_weapon_swap: bool = False,
                     discard_unsaved: bool = False, expected_build: str = "") -> Dict[str, Any]:
    """Import a character from the game, as PoB's Import tab does ("Passive Tree and Jewels",
    "Items and Skills", the same tick boxes). The quest reward passives come in with the tree.

    new_build=true (default) opens a fresh build named after the character first, so no
    saved build is touched; false imports into the open build (undo_edit can revert it),
    which must be `expected_build` (a name or path) when that is given.
    save_as saves the result into PoB's build folder (e.g. "imports/MyChar"). Needs
    character_login once.
    """
    def run() -> Dict[str, Any]:
        common._guard()
        original = None
        if new_build:
            target = common._request("lib_new", timeout=60, name=name, discard=discard_unsaved).get("name") or name
        else:
            with LiveSession(expect=expected_build) as session:
                original, info = session.read_xml(), session.info()
            target = info.file or info.name or ""
        status = _character_list()
        names = {c["name"].lower(): c for c in status.get("characters", [])}
        if name.lower() not in names:
            raise ValueError(f"no character called {name!r}; the account has: "
                             + ", ".join(c["name"] for c in status.get("characters", [])))
        steps = []
        for part, wanted in (("tree", tree), ("items", items)):
            if not wanted:
                continue
            for _attempt in range(3):
                started = common._request("char_import", name=name, part=part, delete_jewels=delete_jewels,
                                   delete_skills=delete_skills, delete_equipment=delete_equipment,
                                   ignore_weapon_swap=ignore_weapon_swap, **common._expect(target))
                finished = _wait_import_tab(lambda st: not st["busy"])
                if (finished.get("last_import") or {}).get("done") or not _wait_out_rate_limit(finished):
                    break
                _character_list()  # a rate-limited import leaves the tab without its list
            record = finished.get("last_import") or {}
            if not record.get("done"):
                raise RuntimeError(f"Path of Building could not import the {part}: {finished.get('status')}")
            steps.append({"part": part, "character": started.get("character"), "pob_says": finished.get("status")})
        result: Dict[str, Any] = {"imported": steps, "character": names[name.lower()]}
        if original is not None:
            undo.push(original, file=info.file, name=info.name, changes=[{"import_character": name}])
            result["undo"] = "undo_edit restores the build as it was before the import"
        if save_as:
            result["saved"] = common._request("lib_save_as", path=save_as, **common._expect(target))
        result.update(common._after(lambda: {"stats": common._calc(common._open_xml())["stats"]}))
        return result
    return common._safe(run)
