"""Tests for the core CLI commands."""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

import poblink_mcp
from poblink_mcp import core_cli
from poblink_mcp.core_cli import diff_cmd, parse_cmd, register, summary, validate_cmd


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def test_parse_summary(runner, fixtures_dir):
    result = runner.invoke(parse_cmd, [str(fixtures_dir / "full-featured.xml")])
    assert result.exit_code == 0
    assert "class:" in result.output
    assert "Ranger" in result.output
    assert "level:      92" in result.output
    assert "socket group" in result.output


def test_parse_json(runner, fixtures_dir):
    result = runner.invoke(parse_cmd, [str(fixtures_dir / "full-featured.xml"), "--json"])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["build"]["className"] == "Ranger"
    assert payload["tree"]["Spec"][0]["treeVersion"] == "1_0"


def test_parse_validate(runner, fixtures_dir, tmp_path):
    result = runner.invoke(parse_cmd, [str(fixtures_dir / "full-featured.xml"), "--validate"])
    assert result.exit_code == 0

    bad = tmp_path / "bad.xml"
    bad.write_text(
        '<?xml version="1.0"?><PathOfBuilding2><Build className="" level="1"/></PathOfBuilding2>',
        encoding="utf-8",
    )
    result = runner.invoke(parse_cmd, [str(bad), "--validate"])
    assert result.exit_code == 1
    assert "E_CLASS" in result.output


def test_parse_errors(runner, tmp_path):
    missing = tmp_path / "missing.xml"
    result = runner.invoke(parse_cmd, [str(missing)])
    assert result.exit_code != 0
    assert "does not exist" in result.output or result.exit_code == 2

    broken = tmp_path / "broken.xml"
    broken.write_text("<PathOfBuilding2>", encoding="utf-8")
    result = runner.invoke(parse_cmd, [str(broken)])
    assert result.exit_code == 2
    assert "error:" in result.output


def test_validate_valid(runner, fixtures_dir):
    result = runner.invoke(validate_cmd, [str(fixtures_dir / "full-featured.xml")])
    assert result.exit_code == 0
    assert "valid:" in result.output
    assert "OK: no issues found" in result.output


def test_validate_warnings_and_strict(runner, fixtures_dir):
    result = runner.invoke(validate_cmd, [str(fixtures_dir / "minimal.xml")])
    assert result.exit_code == 0
    assert "W031" in result.output

    result = runner.invoke(validate_cmd, [str(fixtures_dir / "minimal.xml"), "--strict"])
    assert result.exit_code == 1


def test_validate_invalid_and_json(runner, tmp_path):
    bad = tmp_path / "bad.xml"
    bad.write_text(
        '<?xml version="1.0"?><PathOfBuilding2><Build className="" level="1"/></PathOfBuilding2>',
        encoding="utf-8",
    )
    result = runner.invoke(validate_cmd, [str(bad)])
    assert result.exit_code == 1
    assert "invalid:" in result.output

    result = runner.invoke(validate_cmd, [str(bad), "--json"])
    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["ok"] is False
    assert payload["errors"]


def test_validate_missing_file(runner, tmp_path):
    result = runner.invoke(validate_cmd, [str(tmp_path / "nope.xml")])
    assert result.exit_code != 0


def test_diff_identical(runner, fixtures_dir):
    path = str(fixtures_dir / "full-featured.xml")
    result = runner.invoke(diff_cmd, [path, path])
    assert result.exit_code == 0
    assert "equivalent" in result.output


def test_diff_changed(runner, fixtures_dir, tmp_path):
    original = tmp_path / "a.xml"
    modified = tmp_path / "b.xml"
    build = poblink_mcp.Build.load(fixtures_dir / "full-featured.xml")
    build.save(original)
    build.meta.level = 42
    build.save(modified)

    result = runner.invoke(diff_cmd, [str(original), str(modified)])
    assert result.exit_code == 1
    assert "/Build@level" in result.output
    assert "change(s)" in result.output

    result = runner.invoke(diff_cmd, [str(original), str(modified), "--json"])
    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload[0]["path"] == "/Build@level"

    result = runner.invoke(diff_cmd, [str(original), str(modified), "--quiet"])
    assert result.exit_code == 1
    assert result.output.strip() == ""


def test_diff_error(runner, tmp_path):
    broken = tmp_path / "broken.xml"
    broken.write_text("<PathOfBuilding2>", encoding="utf-8")
    valid = tmp_path / "valid.xml"
    valid.write_text(
        '<?xml version="1.0"?><PathOfBuilding2><Build className="Ranger" level="1"/></PathOfBuilding2>',
        encoding="utf-8",
    )
    result = runner.invoke(diff_cmd, [str(valid), str(broken)])
    assert result.exit_code == 2
    assert "error:" in result.output


def test_summary_helper(full_build):
    text = summary(full_build)
    assert "full-featured.xml" in text
    assert "Deadeye" in text


def test_register_mounts_commands():
    import click

    group = click.Group("poblink_mcp")

    @group.command("hello")
    def hello() -> None:  # pragma: no cover - trivial
        click.echo("hi")

    register(group)
    commands = group.commands
    assert {"parse", "validate", "diff", "hello"} <= set(commands)
    runner = CliRunner()
    result = runner.invoke(group, ["hello"])
    assert result.output.strip() == "hi"


def test_core_commands_exposed():
    names = {command.name for command in core_cli.CORE_COMMANDS}
    assert names == {"parse", "validate", "diff"}


def test_package_cli_mounts_core_commands():
    from poblink_mcp.cli import main

    assert {"parse", "validate", "diff"} <= set(main.commands)
    runner = CliRunner()
    result = runner.invoke(main, ["parse", "fixtures/full-featured.xml"])
    assert result.exit_code == 0
    assert "Ranger" in result.output
