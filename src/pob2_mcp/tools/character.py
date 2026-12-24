"""Character tools: log in to the Path of Exile API and import a character, with PoB's Import tab.

An import that is only saved leaves the screen alone: PoB there downloads the character, because
it has the login, and the hidden PoB imports it (``apply_character`` in lua/character.lua)."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from typing import Any, Dict, Tuple

from .. import background, importer, undo
from ..live import BridgeCommandError, LiveError, LiveSession
from ..pob_calc import PoBUnavailable
from . import build as build_tools, common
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


def _download(name: str) -> Tuple[str, str]:
    """(name, data) of a character that PoB on screen downloads with its login. Its Import tab and
    the open build stay as they are. The data is the game's answer; the login is not in it."""
    import time

    if not common.live_request("char_status")["logged_in"]:
        raise RuntimeError(_LOGIN_NEEDED)
    looked_up = False
    for _attempt in range(4):
        asked = common.live_request("char_download", name=name)["character"]
        deadline = time.monotonic() + 45.0
        answer = common.live_request("char_data")
        while answer["busy"]:
            if time.monotonic() > deadline:
                raise RuntimeError(f"Path of Building did not finish in time: {answer.get('status')}")
            time.sleep(0.4)
            answer = common.live_request("char_data")
        if answer.get("character") != asked:
            raise RuntimeError("another import was started in Path of Building meanwhile; nothing was saved, try again")
        if answer.get("data"):
            return asked, answer["data"]
        if not answer["logged_in"]:
            raise RuntimeError("the saved login to the Path of Exile API has run out and PoB could not renew it. "
                               + _LOGIN_NEEDED)
        if _wait_out_rate_limit(answer):
            continue
        if not looked_up and "Response code: 4" in str(answer.get("status")):
            # perhaps there is no such character: the list knows, and has its exact spelling
            looked_up = True
            found = _listed(name, _character_list())["name"]
            if found != asked:
                name = found
                continue
        break
    raise RuntimeError(f"Path of Building could not download the character: {answer.get('status')}")


def _listed(name: str, status: Dict[str, Any]) -> Dict[str, Any]:
    """The account's character of that name; upper and lower case do not matter."""
    characters = status.get("characters", [])
    for character in characters:
        if character["name"].lower() == name.lower():
            return character
    raise ValueError(f"no character called {name!r}; the account has: " + ", ".join(c["name"] for c in characters))


def _save_character(name: str, save_as: str, parts: Dict[str, bool]) -> Dict[str, Any]:
    """Import a character into a new file in PoB's build folder; nothing changes on screen."""
    if not (parts["tree"] or parts["items"]):
        raise ValueError("nothing to import: tree and items are both false")
    common._guard()
    root = Path(common.live_request("lib_list", recursive=False)["root"])
    folder, stem, exact = "imports", "", bool(save_as.strip())
    if exact:
        folder, _, stem = importer.clean_catalog(importer._without_xml(save_as)).rpartition("/")
        if not stem:
            raise ValueError(f"{save_as!r} has no file name in it")
    taken = f"{folder + '/' if folder else ''}{stem}.xml exists already and was not changed; choose another name."
    if exact and background.saved_file(str(root), f"{folder}/{stem}").exists():
        raise ValueError(taken)

    name, data = _download(name)
    # not through _safe(build=...): when the hidden PoB stops on this character, the one on screen must not try it
    with background.hidden("") if build_tools._hidden_is_ready() else nullcontext() as place:
        try:
            made = common._request("apply_character", timeout=120, data=data, **parts)
            checked = common._calc(made["xml"])
        except BridgeCommandError:
            raise
        except (LiveError, PoBUnavailable) as exc:
            if place is None or place.process is None:
                raise
            raise RuntimeError("the character was not saved, because the hidden copy of Path of Building stopped while "
                               f"it imported it ({background._short(exc)}); try again, or pass open=true") from exc

    directory = root / folder if folder else root
    try:
        directory.mkdir(parents=True, exist_ok=True)
        file = importer._write_new(directory, stem or importer.clean_part(name) or "Character",
                                   made["xml"].encode("utf-8"), exact)
    except FileExistsError as exc:
        raise ValueError(taken if exact else f"could not save the build: {exc}") from exc
    except OSError as exc:
        raise RuntimeError(f"could not save the build: {exc}") from exc
    result = {"path": f"{folder}/{file.name}" if folder else file.name, "character": made["character"],
              "imported": made["imported"],
              "note": "saved, not opened: pass path as build to other tools; open_build shows it in PoB"}
    if made.get("messages"):
        result["pob_messages"] = made["messages"]
    result.update({key: checked[key] for key in ("class", "ascendancy", "level", "stats")})
    if place is not None and place.slower_because:
        result["slower_because"] = place.slower_because
    return result


@mcp.tool()
def import_character(name: str, tree: bool = True, items: bool = True, new_build: bool = True,
                     save_as: str = "", delete_jewels: bool = True, delete_skills: bool = True,
                     delete_equipment: bool = True, ignore_weapon_swap: bool = False,
                     discard_unsaved: bool = False, expected_build: str = "", open: bool = False) -> Dict[str, Any]:
    """Import a character from the game into PoB's build folder, as PoB's Import tab does ("Passive
    Tree and Jewels", "Items and Skills", the same tick boxes). The quest reward passives come in
    with the tree. The build open in PoB stays as it is. Needs character_login once, and a build
    open in PoB, because its Import tab downloads the character.

    It is saved in the folder "imports" under the character's name, with a number when that is
    taken. save_as gives the whole path instead (e.g. "guides/MyChar") and is refused when that
    file exists. Returns `path`, which other tools take as `build`, PoB's numbers and what PoB
    said about each part. open_build(path) shows it in PoB.

    open=true opens it in PoB as a new build instead, and saves it only with save_as; refused while
    the open build has unsaved changes, unless discard_unsaved=true drops them.
    new_build=false imports into the open build (undo_edit can revert it), which must be
    `expected_build` (a name or path) when that is given.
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
        character = _listed(name, status)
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
        result: Dict[str, Any] = {"imported": steps, "character": character}
        if original is not None:
            undo.push(original, file=info.file, name=info.name, changes=[{"import_character": name}])
            result["undo"] = "undo_edit restores the build as it was before the import"
        if save_as:
            result["saved"] = common._request("lib_save_as", path=save_as, **common._expect(target))
        result.update(common._after(lambda: {"stats": common._calc(common._open_xml())["stats"]}))
        return result
    if new_build and not open:
        return common._safe(_save_character, name, save_as, {
            "tree": tree, "items": items, "delete_jewels": delete_jewels, "delete_skills": delete_skills,
            "delete_equipment": delete_equipment, "ignore_weapon_swap": ignore_weapon_swap})
    return common._safe(run)
