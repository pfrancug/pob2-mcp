"""Build tools: read, edit and save the open build, sets, Configuration, build codes and
character import."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .. import live_edit, live_gems, undo
from ..api import Build
from ..live import BuildInfo, LiveError, LiveSession
from ..pob_calc import PoBUnavailable
from . import changes as changes_tools, common, skill_options as options_tools
from .common import mcp


def _item_name(item: Any) -> str:
    return " / ".join(x for x in (getattr(item, "name", None), getattr(item, "base_type", None)) if x)


@mcp.tool()
def get_build(stored_items: bool = False) -> Dict[str, Any]:
    """The open build: file, name, class, ascendancy, level, unsaved changes, skill groups, item
    slots (a jewel on the passive tree is in slot "Jewel <passive id>") and passives.

    `passives` names the keystones, notables, ascendancy passives, jewel sockets, free quest
    rewards (with the option chosen) and passives granted by items, counts the small ones, and
    has the points used; find_passives with taken=true lists every one with its stats.

    stored_items=true adds `stored_items`: the items the build keeps but does not wear now,
    each with its `id`, name and, when another item set wears it, `in_item_sets` (set: slot).
    get_item("item <id>") gives one's text.
    """
    def run() -> Dict[str, Any]:
        with LiveSession() as session:
            info = session.info()
            build = Build.loads(session.read_xml())
        items = {}
        for slot in build.items.worn():
            item = build.items.get_item(slot)
            if item is not None:
                items[slot] = _item_name(item)
        out = {"info": info.raw, "skills": live_gems.read_skill_groups(build),
               "items": items, "passive_nodes": len(build.tree.nodes()),
               "weapon_set": build.items.active_weapon_set()}
        idle = sorted(set(build.items.jewel_sockets()) - set(items))
        if idle:
            out["jewels_in_sockets_not_taken"] = {
                slot: build.items.get_item(slot).name or build.items.get_item(slot).base_type for slot in idle}
        try:
            taken = common._request("look_taken")
            out["passives"] = {k: v for k, v in taken.items() if v not in ([], None)}
        except (LiveError, PoBUnavailable) as exc:
            out["passives_not_read"] = str(exc)
        if stored_items:
            out["stored_items"] = [{**entry, "item": _item_name(entry["item"])} for entry in build.items.stored()]
        flasks = live_edit.flask_states(build)
        if flasks:
            out["flasks_on"] = flasks
        sets: Dict[str, List[int]] = {}
        for node, number in sorted(build.tree.weapon_sets().items()):
            sets.setdefault(str(number), []).append(node)
        if sets:
            out["weapon_set_passives"] = sets
        return out
    return common._safe(run)


@mcp.tool()
def skill_options(group: int = 0, expected_build: str = "") -> Dict[str, Any]:
    """What can be chosen for the skills of the open build, as in PoB's sidebar: which skill
    of a group is shown, a skill's `parts` (e.g. projectile or explosion), its stages (with the
    most PoB counts), the minion (spectre, companion or a list) and which of its skills is used.

    Each entry also has what is chosen now (`part`, `stages`, `minion`, `minion_skill`, `minion_part`), and
    `gem`, the index edit_build's set_gem takes to change it. group: only that skill group (0 =
    all). A switched-off gem has no entry. Nothing is changed.
    """
    def run() -> Dict[str, Any]:
        with common.Bridge(timeout=60.0) as bridge:
            xml = bridge.read(expect=expected_build) if expected_build else bridge.read()
            groups = options_tools.read(bridge, xml, group)
        for entry in groups:
            entry.pop("gems", None)
        return {"source": "Path of Building", "groups": groups}
    return common._safe(run)


@mcp.tool()
def get_build_xml() -> Dict[str, Any]:
    """The open build as the XML PoB would save."""
    return common._safe(lambda: {"xml": common._open_xml()})


@mcp.tool()
def get_item(slot: str) -> Dict[str, Any]:
    """The full item text in a slot of the open build (e.g. "Helmet", "Weapon 1", "Ring 2", or
    "Jewel 20785" for a jewel on the passive tree; get_build lists the slots in use), or of a
    stored item that is not worn ("item 12", ids from get_build with stored_items=true).

    `not_read_by_pob` lists what PoB does not understand of the item's lines, so its numbers
    leave that out. PoB also marks a few harmless lines, such as when a charm is used.
    `pob` is what PoB works out about the item: weapon DPS or defences, flask and charm values
    with what a charm does while active, the requirements after its own modifiers, the values
    its "(min-max)" ranges are rolled at, and the empowerments Pragmatism takes from the charms.
    """
    def run() -> Dict[str, Any]:
        build = Build.loads(common._open_xml())
        by_id = re.fullmatch(r"\s*item\s+(\d+)\s*", slot, re.IGNORECASE)
        item = build.items.get_item_by_id(by_id.group(1)) if by_id else build.items.get_item(slot)
        if item is None and by_id:
            return {"slot": slot, "text": None, "note": "the build stores no item with that id"}
        if item is None:
            filled = build.items.worn()
            known = slot in build.items.slots() or build.items.jewel_node(slot) is not None
            return {"slot": slot, "text": None,
                    "note": ("this slot is empty" if known else "there is no slot with that name")
                    + f"; slots with an item: {', '.join(filled) or 'none'}"}
        out = {"slot": slot, "text": common._item_text(item.raw_text)}
        node = build.items.jewel_node(slot)
        if node is not None and node not in build.tree.nodes():
            out["note"] = f"passive {node} is not taken, so this jewel does nothing"
        out.update(common._unread_lines(out["text"]))
        try:
            details = common._request("look_item", text=out["text"]).get("details")
            if details:
                out["pob"] = details
        except LiveError as exc:
            out["pob_not_read"] = str(exc)
        return out
    return common._safe(run)


@mcp.tool()
def get_stats(fields: Optional[List[str]] = None, xml: str = "", skills: bool = True,
              expected_build: str = "") -> Dict[str, Any]:
    """PoB's numbers for the open build (or for build XML you pass).

    fields: keys of PoB's output (e.g. ["TotalDPS", "Life"]); default is what PoB's
    sidebar shows. Each weapon's own numbers and the main skill's minion are named
    "MainHand.AverageHit", "OffHand.Speed", "Minion.Life"; "Minion.*" returns all of
    them, ["*"] everything. null means no limit (infinite).
    skills: also return each skill group's own numbers (damage, speed, hit chance, cost)
    under "skills", so a build with several attacks shows what each one does. A minion skill has its
    damage under `minion` (one minion; its own stats show 0) and as MinionDPS.
    With skills the answer also says what the numbers leave out: `not_modelled` lists what the
    build uses and PoB does not (fully) count, so a 0 there is not "worth nothing", and
    `damage_notes` explains a 0 (no usable weapon, a skill switched off, a main skill without
    damage) and what TotalDPS, CombinedDPS and FullDPS each cover. Pass both on to the user.
    `banners_in_game` is there when the build uses banners PoB makes too strong or leaves out:
    the stats that differ, as PoB shows them (`pob`) and with the banners as strong as in game
    (`in_game`). Tell the user both.
    expected_build: name or path of the build that must be open; refuses if another one is.
    """
    def run() -> Dict[str, Any]:
        text = xml or common._open_xml(expected_build)
        answer = {"source": "Path of Building", **common._calc(text, fields, skills)}
        answer.update(common._banners_in_game(text, answer["stats"], fields))
        return answer
    return common._safe(run)


@mcp.tool()
def edit_build(changes: List[Dict[str, Any]], save: bool = False, expected_build: str = "") -> Dict[str, Any]:
    """Apply changes to the open build in PoB, then return PoB's new numbers.

    Each change is one of:
      {"type": "item", "slot": "Helmet", "text": "<full item text>"}
      {"type": "equip", "slot": "Ring 2", "item_id": 7}: wear an item the build already
          stores, by its id (optimize_build gives it); the item that was in the slot stays stored
      {"type": "remove_item", "slot": "Ring 2"}
      {"type": "level", "value": 90}
      {"type": "allocate" | "deallocate", "nodes": [12345, ...]}
      {"type": "allocate", "nodes": [...], "weapon_set": 1}: take passives into weapon set
          1-3 (PoB's weapon-set points; they count only while that set is in use). PoB keeps
          ascendancy passives, keystones and jewel sockets in the main tree; the Master at
          Arms passives that only work in a weapon set need weapon_set
      {"type": "weapon_set", "nodes": [...], "weapon_set": 2}: move allocated passives to
          another weapon set, or back to the main tree with 0
      {"type": "quest_rewards"}: take every quest reward passive with a single reward
          (free, standing alone on the tree); pick-one rewards come back in `choose_next`
      {"type": "choose", "nodes": {"22820": "Kabala Clan Relic"}}: take a pick-one passive
          (quest rewards such as Clan Relics or the Tattoos) with that option, by its name,
          effect id or a word of its stats (build_warnings lists the options)
      {"type": "attributes", "nodes": {"12345": "Dexterity"}}: the attribute an
          Attribute passive gives (Strength, Dexterity or Intelligence)
      {"type": "config", "name": "enemyLevel", "value": 84}
      {"type": "add_gem", "group": 1, "name": "Rapid Attacks I", "level": 1, "quality": 0}
      {"type": "replace_gem", "group": 1, "index": 2, "name": "...", "level": 20}
      {"type": "remove_gem", "group": 1, "index": 3}
      {"type": "set_gem", "group": 1, "index": 3, "enabled": false}: switch a gem on or off,
          or change its "level" or "quality". Choices of the gem's skill, also for add_gem,
          replace_gem and the gems of add_group (skill_options lists them; names or numbers):
          "minion": "Chaos Zealot" (the spectre or companion, by name or id; add_gem takes
          "Spectre: <name>" and "Companion: <name>" too), "minion_skill", "minion_part", "part", "stages",
          and "count" (how many PoB counts, e.g. in Full DPS)
      {"type": "add_group", "label": "Boss", "gems": ["Spark", {"name": "...", "level": 18}]}:
          a new skill group at the end of the list; optional "enabled" and "main": true
      {"type": "set_group", "group": 2, "label": "Clear", "enabled": false}: rename a group,
          switch it on or off; "full_dps": true counts it in FullDPS, "skill" picks which of
          its skills PoB shows, by name or number
      {"type": "flask", "slot": "Flask 1", "active": true}: count the flask or charm in that
          slot as in use, or not
      {"type": "remove_group", "group": 2}: later groups move up by one, also for the
          changes that follow in the same list. A group an item or passive grants can only
          be switched off
      {"type": "main_group", "group": 2}
    Groups and indexes are 1-based (see get_build). save=true also writes the file.
    The open build must have a file: save a new one first with save_build_as.
    expected_build: name or path of the build that must be open; refuses if another one is.
    The answer's `build` names the build that was changed.
    """
    return common._safe(lambda: _edit_live(changes, save, expected_build))


def _edit_live(changes: List[Dict[str, Any]], save: bool = False, expected_build: str = "") -> Dict[str, Any]:
    """Apply a change list to the open build in PoB, with an undo step and PoB's before/after."""
    common._guard()
    with LiveSession(expect=expected_build) as session:
        original = session.read_xml()
        before = common._calc(original)["stats"]
        build = Build.loads(original)
        applied = changes_tools._apply_changes(build, changes, session.bridge)
        info = session.info()
        try:
            pushed = session.push(build, save=save)
        except Exception:
            _rollback(session, original, info)
            raise
        snapshot = undo.push(original, file=info.file, name=info.name, changes=applied)
        stats = common._after(lambda: {"stats": common._delta(before, common._calc(session.read_xml())["stats"])})
    return {"build": info.name, "applied": applied, "saved": bool(pushed.saved), "notes": pushed.notes,
            "undo": f"undo_edit restores the build as it was (step {snapshot})", **stats}


def _rollback(session: LiveSession, original: str, info: BuildInfo) -> None:
    """Put the build back after a failed push, so a half-applied edit never stays. Only
    while the edited build is still the open one (its opening number may have changed)."""
    try:
        session.bridge.open_id, session.expect = None, info.file or info.name
        session.push(Build.loads(original), save=False, verify=False)
    except Exception:  # noqa: BLE001 - the original error is the one to report
        pass


def _apply_winner(answer: Dict[str, Any], apply: int, measured_build: str = "") -> None:
    """optimize_*'s `apply`: put result number `apply` into the open build (not saved) and
    add PoB's before/after and the undo step to the answer. `measured_build` is the build the
    search ran on: a search takes minutes, and another build may be open by now."""
    if not apply:
        return
    results = answer.get("results") or []
    if not results:
        answer["applied"] = {"error": "nothing was applied: " + (
            "the search ran out of time before it found a change that helps" if answer.get("stopped_early")
            else "the search found no change that helps")}
        return
    if not 1 <= apply <= len(results):
        answer["applied"] = {"error": f"nothing was applied: apply is a rank from 1 to {len(results)}"}
        return
    result = _edit_live(results[apply - 1]["changes"], save=False, expected_build=measured_build)
    result["rank"] = apply
    answer["applied"] = result


@mcp.tool()
def undo_edit(expected_build: str = "") -> Dict[str, Any]:
    """Undo the last edit_build / set_config on the open build (several steps are kept).

    Restores the build as it was before that edit, in PoB; not written to disk.
    Refuses if a different build is open now, or not `expected_build` (a name or path).
    """
    def run() -> Dict[str, Any]:
        step = undo.peek()
        if step is None:
            return {"error": "nothing to undo"}
        common._guard()
        with LiveSession(expect=expected_build) as session:
            info = session.info()
            same = info.file == step["file"] if step.get("file") else not info.file and info.name == step.get("name")
            if not same:
                return {"error": f"the last edit was made to {step.get('name') or 'another build'}, "
                                 f"but {info.name or 'a different build'} is open now; open that build first"}
            current = session.read_xml()
            session.push(Build.loads(step["xml"]), save=False)
            undo.pop()
            stats = common._after(lambda: {"stats": common._delta(
                common._calc(current)["stats"], common._calc(session.read_xml())["stats"])})
        return {"undone": step.get("changes"), "steps_left": undo.count(), **stats}
    return common._safe(run)


@mcp.tool()
def save_build(expected_build: str = "") -> Dict[str, Any]:
    """Write the open build to its file (PoB's own save; a backup copy is kept).
    expected_build: name or path of the build that must be open; refuses if another one is."""
    def run() -> Dict[str, Any]:
        common._guard()
        with LiveSession(expect=expected_build) as session:
            return session.save()
    return common._safe(run)


def _http(url: str, data: Optional[bytes] = None) -> str:
    import urllib.request

    request = urllib.request.Request(url, data=data, headers={"User-Agent": "pob2-mcp"})
    if data is not None:
        request.add_header("Content-Type", "application/x-www-form-urlencoded")
    import urllib.error

    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - https sites from PoB's list
            return response.read().decode("utf-8", errors="replace").strip()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise ValueError(f"the site has no build at {url} (it may have been removed or the link is wrong)") from exc
        raise ValueError(f"the site answered {exc.code} {exc.reason} for {url}") from exc
    except urllib.error.URLError as exc:
        raise ValueError(f"could not reach {url}: {exc.reason}") from exc


def _code_from(code_or_link: str) -> str:
    text = code_or_link.strip()
    if not text.lower().startswith(("http://", "https://")):
        return text
    site = common._request("code_site", link=text)
    if not site.get("download_url"):
        raise ValueError("Path of Building does not know that site; it reads links from: "
                         + ", ".join(site.get("sites") or []))
    return _http(site["download_url"])


@mcp.tool()
def export_build_code(path: str = "") -> Dict[str, Any]:
    """The build code (as PoB's Import/Export tab makes it) for the open build, or for a
    saved build given its path in PoB's build folder. Paste it into PoB or a build site."""
    def run() -> Dict[str, Any]:
        if path:
            return {"path": path, **common._request("code_encode", xml=common._library_file(path))}
        return common._request("code_encode")
    return common._safe(run)


@mcp.tool()
def import_build(code_or_link: str, name: str = "Imported build", save_as: str = "",
                 discard_unsaved: bool = False) -> Dict[str, Any]:
    """Open a build from a build code or a link from a build site PoB knows (pobb.in,
    poe.ninja, Maxroll, pob.codes, poe2db, pastebin, ...). It opens as a new build in PoB;
    save_as also saves it into PoB's build folder (e.g. "guides/Ice Shot")."""
    def run() -> Dict[str, Any]:
        code = _code_from(code_or_link)
        xml = common._request("code_decode", code=code)["xml"]
        opened = common._request("lib_new", timeout=60, name=name, xml=xml, discard=discard_unsaved)
        result: Dict[str, Any] = {"opened": opened}
        if save_as:
            result["saved"] = common._request("lib_save_as", path=save_as, **common._expect(name))
        with common.Bridge() as bridge:
            result["build"] = {k: v for k, v in bridge.info().items() if k in ("name", "class", "ascendancy", "level")}
        return result
    return common._safe(run)


@mcp.tool()
def share_build(site: str = "pobb.in", confirm: bool = False) -> Dict[str, Any]:
    """Upload the open build to a build site and return its public link (as PoB's
    Export does). Anyone with the link can see the build: ask the user, then pass confirm=true."""
    if not confirm:
        return {"error": "not uploaded: the link is public; ask the user, then pass confirm=true"}

    def run() -> Dict[str, Any]:
        target = common._request("code_site", label=site)
        if not target.get("post_url"):
            raise ValueError(f"PoB has no upload address for {site}")
        code = common._request("code_encode")["code"]
        reply = _http(target["post_url"], data=(target.get("post_fields") or "").encode() + code.encode())
        return {"site": target["label"], "link": (target.get("code_out") or "") + reply}
    return common._safe(run)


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


@mcp.tool()
def list_sets() -> Dict[str, Any]:
    """The open build's passive trees, item sets, skill sets and config sets, and which
    one is active in each. A tree also shows its class, ascendancy, tree version and the
    points it uses. `loadouts` are PoB's named loadouts (a tree, item set, skill set and
    config set that share a name); switch with switch_set."""
    return common._look("set_list")


@mcp.tool()
def switch_set(tree: str = "", items: str = "", skills: str = "", config: str = "",
               loadout: str = "", expected_build: str = "") -> Dict[str, Any]:
    """Make another passive tree, item set, skill set or config set of the open build the
    active one, as PoB's own dropdowns do, or switch a whole loadout. Give a name (exact,
    or a part that matches one set) or the id from list_sets. Several can be given at once.

    Returns the lists again and PoB's headline numbers for the build as it is now. The
    switch changes the open build only; save_build writes it. Switch back the same way.
    expected_build: name or path of the build that must be open; refuses if another one is.
    """
    def run() -> Dict[str, Any]:
        common._guard()
        wanted = {key: value for key, value in (("tree", tree), ("items", items), ("skills", skills),
                                                ("config", config), ("loadout", loadout)) if value != ""}
        answer = common._request("set_switch", **wanted, **common._expect(expected_build))
        answer.update(common._after(lambda: {"stats": common._calc(common._open_xml())["stats"]}))
        return answer
    return common._safe(run)


@mcp.tool()
def list_config(query: str = "", relevant_only: bool = True, changed_only: bool = False,
                limit: int = 60, offset: int = 0) -> Dict[str, Any]:
    """The open build's Configuration options as PoB lists them: enemy (boss, level,
    resistances), charges, conditions ("always moving", "on full life"), ... (quest rewards
    are passives on the tree since PoB 0.27: build_warnings lists them)

    Each has var (pass it to set_config), label, section, value, default and, for lists,
    the options. relevant_only keeps what PoB shows for this build; changed_only keeps
    options that differ from the default. `applied` is the value PoB calculates with: the
    chosen one, else PoB's own, which it works out for numbers such as the enemy's level,
    resistances and damage (`filled_in_by_pob`). `custom_modifiers` lists the typed-in
    modifiers, with the lines PoB cannot read in `not_read`. offset skips options, for the next page.
    """
    return common._look("look_config", query=query, relevant_only=relevant_only, changed_only=changed_only, limit=limit,
                        offset=offset or None)


def _config_value(option: Dict[str, Any], value: Any) -> Any:
    if value is None:
        return None
    kind = option.get("type")
    if kind == "check":
        if isinstance(value, str):
            if value.lower() not in ("true", "false", "yes", "no", "on", "off", "1", "0"):
                raise ValueError(f"{option['var']} is a tick box: give true or false")
            return value.lower() in ("true", "yes", "on", "1")
        return bool(value)
    if kind == "list":
        for entry in option.get("options") or []:
            if value == entry["value"] or str(value).lower() in (str(entry["value"]).lower(), entry["label"].lower()):
                return entry["value"]
        choices = ", ".join(f"{e['label']} ({e['value']})" for e in option.get("options") or [])
        raise ValueError(f"{option['var']} has no option {value!r}; choose one of: {choices}")
    if kind in ("count", "integer", "countAllowZero", "float"):
        number = float(value)
        return int(number) if number.is_integer() else number
    return value


@mcp.tool()
def set_config(settings: Dict[str, Any], save: bool = False, expected_build: str = "") -> Dict[str, Any]:
    """Change Configuration options of the open build, e.g.
    {"enemyIsBoss": "Uber", "conditionMoving": true, "conditionFullLife": true}.

    Keys are vars from list_config; list options take their value or label, and null sets
    an option back to PoB's own value. Returns
    PoB's numbers before and after. Not written to disk unless save=true.
    expected_build: name or path of the build that must be open; refuses if another one is.
    """
    def changes() -> List[Dict[str, Any]]:
        known = common._request("look_config", vars=list(settings), limit=200)
        options = {option["var"]: option for option in known.get("options", [])}
        unknown = [var for var in settings if var not in options]
        if unknown:
            raise ValueError(f"PoB has no config option {', '.join(unknown)}; use list_config to find the var")
        return [{"type": "config", "name": var, "value": _config_value(options[var], value)}
                for var, value in settings.items()]
    prepared = common._safe(lambda: {"changes": changes()})
    if "error" in prepared:
        return prepared
    return edit_build(prepared["changes"], save=save, expected_build=expected_build)
