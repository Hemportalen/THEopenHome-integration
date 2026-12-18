"""Tests for the file installer (no Home Assistant needed)."""

from pathlib import Path

from custom_components.thesmarthome.const import ALL_MODULES, PAYLOAD_DIR
from custom_components.thesmarthome.installer import restore_backup, sync

CONF = """default_config:

homeassistant:
  name: Home
  unit_system: metric

frontend:
  themes: !include_dir_merge_named themes

automation: !include automations.yaml
"""


def run(config: Path, modules=ALL_MODULES):
    return sync(config, PAYLOAD_DIR, modules, ALL_MODULES, stamp="test")


def test_fresh_install(tmp_path: Path) -> None:
    (tmp_path / "configuration.yaml").write_text(CONF)
    result = run(tmp_path)

    core = tmp_path / "packages/thesmarthome/core/thesmarthome_core.yaml"
    assert core.exists()
    assert (tmp_path / "packages/thesmarthome/panels/thesmarthome_panels.yaml").exists()
    assert (tmp_path / "www/skarmslackare/bildspel").is_dir()

    conf = (tmp_path / "configuration.yaml").read_text()
    assert "  packages: !include_dir_named packages" in conf
    assert conf.count("themes:") == 1
    assert (tmp_path / "configuration.yaml.thesmarthome-backup-test").read_text() == CONF
    assert result.backup == "configuration.yaml.thesmarthome-backup-test"
    assert result.changed and not result.manual_includes


def test_second_run_changes_nothing(tmp_path: Path) -> None:
    (tmp_path / "configuration.yaml").write_text(CONF)
    run(tmp_path)
    again = run(tmp_path)
    assert not again.changed
    assert again.backup is None


def test_owned_files_updated_user_files_kept(tmp_path: Path) -> None:
    (tmp_path / "configuration.yaml").write_text(CONF)
    run(tmp_path)
    core = tmp_path / "packages/thesmarthome/core/thesmarthome_core.yaml"
    core.write_text("# edited\n")
    own = tmp_path / "packages/my_package.yaml"
    own.write_text("# mine\n")
    readme = tmp_path / "custom_sentences/sv/README.md"
    readme.write_text("# my readme\n")

    result = run(tmp_path)
    assert "packages/thesmarthome/core/thesmarthome_core.yaml" in result.updated
    assert core.read_text() != "# edited\n"
    assert own.read_text() == "# mine\n"
    assert readme.read_text() == "# my readme\n"


def test_deselected_module_removed(tmp_path: Path) -> None:
    (tmp_path / "configuration.yaml").write_text(CONF)
    run(tmp_path)
    result = run(tmp_path, ["core", "lighting"])
    assert not (tmp_path / "packages/thesmarthome/energy").exists()
    assert (tmp_path / "packages/thesmarthome/lighting").is_dir()
    assert "packages/thesmarthome/energy/thesmarthome_energy.yaml" in result.removed


def test_existing_packages_include_left_alone(tmp_path: Path) -> None:
    conf = "homeassistant:\n  packages: !include packages.yaml\n"
    (tmp_path / "configuration.yaml").write_text(conf)
    result = run(tmp_path)
    text = (tmp_path / "configuration.yaml").read_text()
    assert "packages: !include packages.yaml" in text
    assert "!include_dir_named" not in text
    assert ("homeassistant", "packages", "!include_dir_named packages") in result.manual_includes
    # frontend was missing, so it is added at the end.
    assert text.endswith("frontend:\n  themes: !include_dir_merge_named themes\n")


def test_indent_follows_block(tmp_path: Path) -> None:
    (tmp_path / "configuration.yaml").write_text("homeassistant:\n    name: Home\n")
    run(tmp_path)
    assert "    packages: !include_dir_named packages" in (
        tmp_path / "configuration.yaml"
    ).read_text()


def test_one_line_parent_needs_manual(tmp_path: Path) -> None:
    (tmp_path / "configuration.yaml").write_text("homeassistant: !include ha.yaml\n")
    result = run(tmp_path)
    assert ("homeassistant", "packages", "!include_dir_named packages") in result.manual_includes


def test_secrets_added_without_touching_existing(tmp_path: Path) -> None:
    conf = CONF.replace("  name: Home", "  name: !secret home_name")
    (tmp_path / "configuration.yaml").write_text(conf)
    (tmp_path / "secrets.yaml").write_text("api_key: abc")
    result = run(tmp_path)
    secrets = (tmp_path / "secrets.yaml").read_text()
    assert secrets.startswith("api_key: abc\n")
    assert 'home_name: "My home"' in secrets
    assert result.missing_secrets == ["home_name"]
    assert not run(tmp_path).missing_secrets


def test_restore_backup(tmp_path: Path) -> None:
    (tmp_path / "configuration.yaml").write_text(CONF)
    result = run(tmp_path)
    restore_backup(tmp_path, result.backup)
    assert (tmp_path / "configuration.yaml").read_text() == CONF


def test_satellite1_firmware_parts_for_esphome(tmp_path: Path) -> None:
    (tmp_path / "configuration.yaml").write_text(CONF)
    run(tmp_path)
    assert (tmp_path / "esphome/thesmarthome/timers.yaml").exists()
    assert (tmp_path / "esphome/thesmarthome/hej-huset.yaml").exists()


def test_configuration_yaml_wins(tmp_path: Path) -> None:
    """Home Assistant refuses a whole package that repeats a setting configuration.yaml has."""
    import yaml

    (tmp_path / "configuration.yaml").write_text(
        CONF
        + "\nhttp:\n  ip_ban_enabled: false\n  login_attempts_threshold: 10\n  use_x_forwarded_for: true\n"
        + "\nrecorder:\n  purge_keep_days: 10\n  exclude:\n    domains:\n      - sun\n"
    )
    run(tmp_path)
    text = (tmp_path / "packages/thesmarthome/core/thesmarthome_core.yaml").read_text()
    core = yaml.safe_load(text)
    assert "http" not in core  # both of its settings are the user's
    assert "purge_keep_days" not in core["recorder"] and "exclude" not in core["recorder"]
    assert core["recorder"]["commit_interval"] == 5
    assert core["input_select"]["thesmarthome_house_mode"]["options"][0] == "home"
    assert "# purge_keep_days: set in configuration.yaml" in text
    assert not run(tmp_path).changed  # the trimmed copy is not rewritten every time


def test_nothing_taken_keeps_the_package_as_it_is(tmp_path: Path) -> None:
    (tmp_path / "configuration.yaml").write_text(CONF)
    run(tmp_path)
    rel = "packages/thesmarthome/core/thesmarthome_core.yaml"
    assert (tmp_path / rel).read_bytes() == (PAYLOAD_DIR / rel).read_bytes()
