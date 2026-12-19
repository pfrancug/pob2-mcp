"""PoB writes ``tostring(nil)`` -> ``"nil"`` for Lua fields it never set.

Real saves carry it in many numeric attributes (``statSetIndex``, ``corruptLevel``,
``count``, ``mainActiveSkillCalcs``, ...). The file layer must read such a save,
treat ``nil`` as "not set", and write it back byte for byte.
"""

from poblink_mcp import live_edit, live_gems, loads
from poblink_mcp.validation import validate_build

NIL_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    "<PathOfBuilding2>\n"
    '\t<Build className="Ranger" ascendClassName="Deadeye" level="nil" mainSocketGroup="nil" '
    'targetVersion="0_1" viewMode="TREE"/>\n'
    '\t<Skills activeSkillSet="1">\n'
    '\t\t<SkillSet id="1">\n'
    '\t\t\t<Skill mainActiveSkillCalcs="nil" includeInFullDPS="nil" enabled="true" '
    'slot="Weapon 1" mainActiveSkill="nil">\n'
    '\t\t\t\t<Gem level="nil" quality="nil" count="nil" statSetIndex="nil" statSetIndexCalcs="nil" '
    'corrupted="nil" corruptLevel="nil" enabled="true" nameSpec="Ice Shot" '
    'skillId="IceShotPlayer" gemId="Metadata/Items/Gems/SkillGemIceShot"/>\n'
    "\t\t\t</Skill>\n"
    "\t\t</SkillSet>\n"
    "\t</Skills>\n"
    '\t<Tree activeSpec="nil">\n'
    '\t\t<Spec classId="2" ascendClassId="1" secondaryAscendClassId="nil" treeVersion="0_1" '
    'nodes="1,nil,3" masteryEffects=""/>\n'
    "\t</Tree>\n"
    '\t<Items activeItemSet="1"><ItemSet id="1"/></Items>\n'
    '\t<Config activeConfigSet="1"><ConfigSet id="1">'
    '<Input name="enemyLevel" number="nil"/></ConfigSet></Config>\n'
    "</PathOfBuilding2>\n"
)


def test_nil_save_loads_and_round_trips_byte_for_byte():
    build = loads(NIL_XML)
    assert build.document.to_bytes(force=True).decode() == NIL_XML


def test_nil_numbers_read_as_defaults():
    build = loads(NIL_XML)
    assert build.meta.level == 1
    assert build.meta.main_socket_group == 1
    gem = build.skills.groups()[0].gems[0]
    assert gem.level == 20 and gem.quality == 0
    assert build.tree.nodes() == [1, 3]
    model = build.model()
    model.model_dump_json()


def test_nil_does_not_break_the_live_edit_helpers():
    build = loads(NIL_XML)
    groups = live_gems.read_skill_groups(build)
    assert groups["groups"][0]["gems"][0]["name"] == "Ice Shot"
    live_edit.fingerprint(build)
    live_edit.config_inputs(build)


def test_nil_is_not_reported_as_an_invalid_number():
    report = validate_build(loads(NIL_XML))
    texts = " ".join(issue.message for issue in report.issues)
    assert "mainSocketGroup is not an integer" not in texts
