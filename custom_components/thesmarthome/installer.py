"""Copy the THEsmartHome configuration into Home Assistant's config folder.

This module has no Home Assistant imports, so it can be tested on its own.
Everything here is blocking file I/O and must run in an executor.

Rules (the same as the THEsmartHome Setup app):
- Folders and files owned by THEsmartHome (named "thesmarthome") are kept up to date.
- Nothing else is overwritten. Other files are only added if they are missing.
- configuration.yaml is only changed to add the two include lines, after a backup.
- configuration.yaml wins: a setting it already has (such as http: ip_ban_enabled) is left out of
  the installed package, since Home Assistant refuses a whole package that repeats one.
- secrets.yaml only gets the keys that are missing, with placeholder values.
"""

from __future__ import annotations

import os
import re
import json
import shutil
import tempfile
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

PACKAGES = Path("packages/thesmarthome")

# Folders that belong to THEsmartHome as a whole (besides the package modules).
OWNED_DIRS: tuple[Path, ...] = (
    Path("themes/thesmarthome"),
    Path("blueprints/automation/thesmarthome"),
    Path("blueprints/script/thesmarthome"),
    Path("esphome/thesmarthome"),  # Satellite1 firmware packages and the "Hej huset" model, for ESPHome
)

# Folders that may hold THEsmartHome files next to the user's own.
# Files named thesmarthome_* are owned; other files are only added if missing.
SHARED_DIRS: tuple[Path, ...] = (Path("custom_sentences"),)

# Folders the panels expect to exist (slideshow images stay local).
PANEL_DIRS: tuple[Path, ...] = (Path("www/skarmslackare/bildspel"),)

# Integrations that come with THEsmartHome, packed as payload/integrations/<domain>.zip.
# Each is copied to custom_components/<domain> when it is missing or older.
INTEGRATIONS_DIR = Path("integrations")
CUSTOM_COMPONENTS = Path("custom_components")

INCLUDES: tuple[tuple[str, str, str], ...] = (
    ("homeassistant", "packages", "!include_dir_named packages"),
    ("frontend", "themes", "!include_dir_merge_named themes"),
)

SECRET_RE = re.compile(r"!secret\s+([A-Za-z0-9_]+)")


@dataclass
class SyncResult:
    """What a sync changed and what the user needs to do."""

    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    missing_secrets: list[str] = field(default_factory=list)
    # Includes that could not be added automatically: (parent, child, value).
    manual_includes: list[tuple[str, str, str]] = field(default_factory=list)
    config_changed: bool = False
    backup: str | None = None

    @property
    def changed(self) -> bool:
        """Return True if Home Assistant must restart to load the changes."""
        return bool(self.added or self.updated or self.removed or self.config_changed)


def _same(a: Path, b: Path) -> bool:
    return a.stat().st_size == b.stat().st_size and a.read_bytes() == b.read_bytes()


def _copy(src: Path, dst: Path) -> None:
    """Copy a file atomically, so Home Assistant never reads half a file."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.thesmarthome-tmp")
    shutil.copyfile(src, tmp)
    os.replace(tmp, dst)


def _files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file())


def _sync_owned(src: Path, dst: Path, rel: str, result: SyncResult, text: str | None = None) -> None:
    """Add or overwrite one owned file (with text in place of src's content, if given)."""
    if text is not None and text == src.read_text(encoding="utf-8"):
        text = None
    if text is None:
        if not dst.exists():
            _copy(src, dst)
            result.added.append(rel)
        elif not _same(src, dst):
            _copy(src, dst)
            result.updated.append(rel)
        return
    if dst.exists() and dst.read_text(encoding="utf-8") == text:
        return
    added = not dst.exists()
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.thesmarthome-tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, dst)
    (result.added if added else result.updated).append(rel)


def _sync_dir(
    payload: Path, config: Path, rel_dir: Path, result: SyncResult, taken: dict[str, set[str]] | None = None
) -> None:
    src_root = payload / rel_dir
    if not src_root.is_dir():
        return
    for src in _files(src_root):
        rel = src.relative_to(payload)
        text = None
        if taken and src.suffix == ".yaml":
            text = _without_taken(src.read_text(encoding="utf-8"), taken)
        _sync_owned(src, config / rel, rel.as_posix(), result, text)


# Top-level keys that hold a list or a single value, not settings by name: never trimmed.
_NOT_SETTINGS = ("automation", "script", "scene", "template", "sensor", "binary_sensor", "homeassistant")


def _taken(config: Path) -> dict[str, set[str]]:
    """The settings configuration.yaml sets itself, by top-level key: {"http": {"ip_ban_enabled"}}."""
    conf = config / "configuration.yaml"
    if not conf.exists():
        return {}
    taken: dict[str, set[str]] = {}
    parent = None
    child_indent = None
    for line in conf.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            match = re.match(r"^([A-Za-z0-9_]+):\s*(#.*)?$", line)
            parent = match.group(1) if match and match.group(1) not in _NOT_SETTINGS else None
            child_indent = None
            continue
        if parent is None:
            continue
        indent = len(line) - len(line.lstrip(" "))
        if child_indent is None:
            child_indent = indent
        if indent == child_indent:
            match = re.match(r"^\s+([A-Za-z0-9_]+):", line)
            if match:
                taken.setdefault(parent, set()).add(match.group(1))
    return taken


def _without_taken(text: str, taken: dict[str, set[str]]) -> str:
    """Leave out of a package the settings configuration.yaml already has.

    A parent left with nothing under it is left out too, so Home Assistant does not get an empty one.
    """
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        match = re.match(r"^([A-Za-z0-9_]+):\s*(#.*)?$", line.rstrip("\n"))
        if not match or match.group(1) not in taken:
            out.append(line)
            i += 1
            continue
        names = taken[match.group(1)]
        block = [line]
        j = i + 1
        while j < len(lines) and (not lines[j].strip() or lines[j][0].isspace()):
            block.append(lines[j])
            j += 1
        kept: list[str] = [block[0]]
        skip_indent = None
        child_indent = None
        for row in block[1:]:
            if row.strip() and not row.lstrip().startswith("#"):
                indent = len(row) - len(row.lstrip(" "))
                if child_indent is None:
                    child_indent = indent
                if skip_indent is not None and indent > skip_indent:
                    continue
                skip_indent = None
                name = re.match(r"^\s+([A-Za-z0-9_]+):", row)
                if indent == child_indent and name and name.group(1) in names:
                    skip_indent = indent
                    kept.append(f"{' ' * indent}# {name.group(1)}: set in configuration.yaml\n")
                    continue
            elif skip_indent is not None and row.strip():
                continue  # a comment inside the left-out setting
            kept.append(row)
        if any(r.strip() and not r.lstrip().startswith("#") for r in kept[1:]):
            out.extend(kept)
        else:
            out.append(f"# {match.group(1)}: set in configuration.yaml\n")
            out.extend(r for r in kept[1:] if not r.strip())
        i = j
    return "".join(out)


def _remove_module(config: Path, module: str, result: SyncResult) -> None:
    """Remove a module the user deselected. Only THEsmartHome's own folder is touched."""
    target = config / PACKAGES / module
    if not target.is_dir():
        return
    for f in _files(target):
        result.removed.append(f.relative_to(config).as_posix())
    shutil.rmtree(target)


# --- configuration.yaml ------------------------------------------------------


def _top_level_block(lines: list[str], key: str) -> int | None:
    """Return the index of a top-level "key:" line with nothing after it."""
    pattern = re.compile(rf"^{re.escape(key)}:\s*(#.*)?$")
    for i, line in enumerate(lines):
        if pattern.match(line):
            return i
    return None


def _block_indent(lines: list[str], start: int) -> int:
    """Return the indent used inside the block that starts at lines[start]."""
    for line in lines[start + 1 :]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        return indent if indent > 0 else 2
    return 2


def _block_has_child(lines: list[str], start: int, child: str) -> str | None:
    """Return the child's line inside the block at lines[start], if any."""
    pattern = re.compile(rf"^\s+{re.escape(child)}:")
    for line in lines[start + 1 :]:
        if line.strip() and not line[0].isspace() and not line.startswith("#"):
            break
        if pattern.match(line):
            return line
    return None


def ensure_includes(config: Path, result: SyncResult, stamp: str) -> None:
    """Make sure configuration.yaml loads packages/ and themes/."""
    conf = config / "configuration.yaml"
    if not conf.exists():
        result.manual_includes.extend(INCLUDES)
        return
    text = conf.read_text(encoding="utf-8")
    lines = text.splitlines()
    changed = False

    for parent, child, value in INCLUDES:
        start = _top_level_block(lines, parent)
        if start is None:
            if re.search(rf"^{re.escape(parent)}:", text, re.MULTILINE):
                # "parent: !include something" or similar: leave it to the user.
                result.manual_includes.append((parent, child, value))
                continue
            if lines and lines[-1].strip():
                lines.append("")
            lines.extend([f"{parent}:", f"  {child}: {value}"])
            changed = True
            continue
        existing = _block_has_child(lines, start, child)
        if existing is None:
            indent = " " * _block_indent(lines, start)
            lines.insert(start + 1, f"{indent}{child}: {value}")
            changed = True
        elif not re.match(
            rf"^\s+{child}:\s*!include_dir_(merge_)?named\s+{child}\s*(#.*)?$", existing
        ):
            result.manual_includes.append((parent, child, value))

    if changed:
        backup = conf.with_name(f"configuration.yaml.thesmarthome-backup-{stamp}")
        shutil.copyfile(conf, backup)
        tmp = conf.with_name(".configuration.yaml.thesmarthome-tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(tmp, conf)
        result.backup = backup.name
        result.config_changed = True


def restore_backup(config: Path, backup: str) -> None:
    """Put configuration.yaml back from a backup made by ensure_includes."""
    shutil.copyfile(config / backup, config / "configuration.yaml")


# --- secrets.yaml -------------------------------------------------------------


def _secret_keys(paths: Iterable[Path]) -> set[str]:
    keys: set[str] = set()
    for path in paths:
        if path.is_file() and path.suffix == ".yaml":
            keys.update(SECRET_RE.findall(path.read_text(encoding="utf-8")))
    return keys


def ensure_secrets(config: Path, payload: Path, result: SyncResult) -> None:
    """Add placeholders for every secret our files use that secrets.yaml lacks."""
    paths = [config / "configuration.yaml"]
    if (config / PACKAGES).is_dir():
        paths.extend(_files(config / PACKAGES))
    needed = _secret_keys(paths)
    if not needed:
        return

    secrets = config / "secrets.yaml"
    current = secrets.read_text(encoding="utf-8") if secrets.exists() else ""
    have = set(re.findall(r"^([A-Za-z0-9_]+):", current, re.MULTILINE))

    example = payload / "secrets.example.yaml"
    examples: dict[str, str] = {}
    if example.exists():
        for line in example.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^([A-Za-z0-9_]+):", line)
            if m:
                examples.setdefault(m.group(1), line)

    missing = sorted(needed - have)
    if not missing:
        return
    add = "\n".join(examples.get(k, f'{k}: "CHANGE ME"') for k in missing)
    if current and not current.endswith("\n"):
        current += "\n"
    secrets.write_text(
        f"{current}# Added by THEsmartHome. Replace with your own values.\n{add}\n",
        encoding="utf-8",
    )
    result.missing_secrets = missing


# --- integrations that come with THEsmartHome -----------------------------------


def _version(text: str | None) -> tuple[int, ...]:
    """'0.1.10' -> (0, 1, 10); anything unreadable is the oldest."""
    if not text:
        return ()
    parts = []
    for piece in re.split(r"[.+-]", str(text)):
        if not piece.isdigit():
            break
        parts.append(int(piece))
    return tuple(parts)


def _installed_version(path: Path) -> str | None:
    try:
        return json.loads((path / "manifest.json").read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError):
        return None


def install_integrations(config: Path, payload: Path, domains: Iterable[str], result: SyncResult) -> None:
    """Copy the bundled integrations that are missing or older than ours.

    A newer one (installed by hand or HACS) is left alone. Home Assistant has
    to restart to load a copied integration, which result.changed says.
    """
    for domain in domains:
        archive = payload / INTEGRATIONS_DIR / f"{domain}.zip"
        if not archive.is_file():
            continue
        with zipfile.ZipFile(archive) as zf:
            try:
                ours = json.loads(zf.read("manifest.json")).get("version")
            except (KeyError, ValueError):
                continue
            dst = config / CUSTOM_COMPONENTS / domain
            current = _installed_version(dst)
            if dst.exists() and _version(current) >= _version(ours):
                continue
            rel = (CUSTOM_COMPONENTS / domain).as_posix()
            dst.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
                staged = Path(tmp) / domain
                for member in zf.namelist():
                    target = (staged / member).resolve()
                    if not str(target).startswith(str(staged.resolve())):
                        raise ValueError(f"Unsafe path in {archive.name}: {member}")
                zf.extractall(staged)
                if dst.exists():
                    old = Path(tmp) / f"{domain}.old"
                    os.replace(dst, old)
                    result.updated.append(rel)
                else:
                    result.added.append(rel)
                os.replace(staged, dst)


# --- main entry point -----------------------------------------------------------


def sync(
    config: Path,
    payload: Path,
    modules: Iterable[str],
    all_modules: Iterable[str],
    stamp: str | None = None,
    integrations: Iterable[str] = (),
) -> SyncResult:
    """Bring the THEsmartHome files in config up to date with the payload."""
    result = SyncResult()
    stamp = stamp or datetime.now().strftime("%Y%m%d-%H%M%S")
    selected = set(modules)

    # 1. Package modules: the selected ones are synced, the others removed.
    readme = payload / PACKAGES / "README.md"
    if readme.exists():
        _sync_owned(readme, config / PACKAGES / "README.md", (PACKAGES / "README.md").as_posix(), result)
    taken = _taken(config)
    for module in all_modules:
        if module in selected:
            _sync_dir(payload, config, PACKAGES / module, result, taken)
        else:
            _remove_module(config, module, result)

    # 2. Themes and blueprints owned by THEsmartHome.
    for rel_dir in OWNED_DIRS:
        _sync_dir(payload, config, rel_dir, result)

    # 3. Shared folders: our thesmarthome_* files are kept up to date,
    #    everything else is only added if it is missing.
    for rel_dir in SHARED_DIRS:
        src_root = payload / rel_dir
        if not src_root.is_dir():
            continue
        for src in _files(src_root):
            rel = src.relative_to(payload)
            dst = config / rel
            if src.name.startswith("thesmarthome_"):
                _sync_owned(src, dst, rel.as_posix(), result)
            elif not dst.exists():
                _copy(src, dst)
                result.added.append(rel.as_posix())

    # 4. Folders the panels need.
    if "panels" in selected:
        for rel_dir in PANEL_DIRS:
            (config / rel_dir).mkdir(parents=True, exist_ok=True)

    # 5. Integrations that come with THEsmartHome (the wall panels' own).
    install_integrations(config, payload, integrations, result)

    # 6. configuration.yaml and secrets.yaml.
    ensure_includes(config, result, stamp)
    ensure_secrets(config, payload, result)
    return result
