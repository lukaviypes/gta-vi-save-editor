# -*- coding: utf-8 -*-
"""Core logic for reading, editing, verifying, backing up, and restoring GTA VI (VODKA / Xbox ASAV v2) saves."""

from __future__ import annotations

import json
import os
import re
import shutil
import struct
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

ENGINE_DIR = Path(__file__).resolve().parent / "engine"
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

import gta6_save_tool  # type: ignore
import levels  # type: ignore
import money  # type: ignore
import xboxsave  # type: ignore

# Pure-Python AES-256-CTR fallback if the optional `cryptography` package is not installed
try:
    import cryptography  # noqa: F401
except Exception:
    xboxsave.ctr_crypt = lambda _keys, data: gta6_save_tool.ctr_crypt(data)


SEC_CHAR = 0x22A87829
K_SETS = "$0xdad204f6"
K_NAME = "$0xacec22be"
K_PROFILE = "$0x177caa16"
K_PROFILE_LEVEL = "$0x5a5b3473"
K_REL = "$0xab1347a3"
K_REL_CAP = "$0x41319109"
K_REL_LOW = "$0xe32a3fbf"
K_REL_LEVEL = "$0x650b110b"
K_REL_OFF = "$0xa166f47a"
K_REL_LOCKED = "$0x5a51aa09"

CHAR_HASHES = {
    "lucia": money.joaat("lucia"),   # 0x2fe5af54
    "jason": money.joaat("jason"),   # 0x257e5bac
}

PROFILE_MIN = -100.0
PROFILE_MAX = 10.0

PROFILE_LEVEL_LABELS = {
    0: "0 — Обычный",
    1: "1 — Предупреждение 1",
    2: "2 — На грани",
    3: "3 — Неисправимый (закреплён)",
}

PROFILE_PRESETS = [
    ("professional", "Профессионал (+4.0, ур. 0)", 4.0, 0),
    ("professional_max", "Профессионал макс (+10.0, ур. 0)", 10.0, 0),
    ("hardened", "Закалённый (-25.0, ур. 0)", -25.0, 0),
    ("violent", "Жестокий (-55.0, ур. 0)", -55.0, 0),
    ("psycho", "Психопат (-100.0, ур. 0)", -100.0, 0),
    ("psycho_breaking", "Психопат на грани (-100.0, ур. 2)", -100.0, 2),
    ("irredeemable", "Неисправимый (-100.0, ур. 3)", -100.0, 3),
]

REL_LEVEL_LABELS = {
    0: "0 — Уровень 1/4 (Running on Empty)",
    1: "1 — Уровень 2/4 (Partners in Crime)",
    2: "2 — Уровень 3/4 (Crazy in Love)",
    3: "3 — Уровень 4/4 (Hot Together)",
}

MUSCLE_LABELS = {
    "lucia": {
        0: "1/5 — Низкие (40)",
        1: "2/5 — Средние (60)",
        2: "3/5 — Высокие (80)",
        3: "4/5 — Рельефные (90)",
        4: "5/5 — Максимум (100, жир 1/4)",
    },
    "jason": {
        0: "1/4 — Низкие (40)",
        1: "2/4 — Средние (60)",
        2: "3/4 — Высокие (80)",
        3: "4/4 — Максимум (100, жир 1/4)",
    },
}

WEIGHT_LABELS = {
    0: "1/4 — Минимальный (40)",
    1: "2/4 — Небольшой (60)",
    2: "3/4 — Средний (80)",
    3: "4/4 — Максимальный (100)",
}


_KEYS_CACHE = None


def get_keys():
    global _KEYS_CACHE
    if _KEYS_CACHE is None:
        key_src = (ENGINE_DIR / "gta6_save_tool.py").read_bytes()
        _KEYS_CACHE = xboxsave.parse_keys(key_src)
    return _KEYS_CACHE


def suggest_rel_level(score: int, current_level: int = 2) -> int:
    """Suggests the game's 0-based relationshipLevel (0..3) for a given score."""
    if score >= 90:
        return 3
    if score >= 69:
        return 2
    if score >= 40:
        return 1
    if score < 25:
        return 0
    return max(0, min(3, current_level))


def detect_default_saves_root() -> Optional[Path]:
    """Auto-detect active VODKA (or fallback Six-Seven Launcher) saves folder."""
    appdata = os.environ.get("APPDATA", "")
    localappdata = os.environ.get("LOCALAPPDATA", "")

    candidates: List[Path] = []
    if appdata:
        cfg_path = Path(appdata) / "app.skuza.vodka" / "launcher-config.json"
        if cfg_path.is_file():
            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                data_dir = cfg.get("paths", {}).get("dataDir")
                if data_dir:
                    candidates.append(Path(data_dir))
            except Exception:
                pass
        candidates.append(Path(appdata) / "app.skuza.vodka" / "data")

    if localappdata:
        candidates.append(Path(localappdata) / "larp" / "data")
        candidates.append(Path(localappdata) / "Six-Seven Launcher" / "Larp" / "data")

    for cand in candidates:
        resolved = resolve_saves_container_dir(cand)
        if resolved is not None:
            return resolved
    return None


def resolve_saves_container_dir(folder: Path) -> Optional[Path]:
    """Given a data/, 7952987A/, saves/, or direct container directory, returns the folder containing SARC* slots."""
    if not folder or not folder.is_dir():
        return None

    # Direct folder containing SARC* directories
    if any(p.is_dir() and p.name.startswith("SARC") for p in folder.iterdir()):
        return folder

    # Search down to depth 5 for a directory containing SARC* folders (skipping backups)
    queue: List[Tuple[Path, int]] = [(folder, 0)]
    while queue:
        cur, depth = queue.pop(0)
        if depth > 5:
            continue
        try:
            children = list(cur.iterdir())
        except OSError:
            continue
        if any(c.is_dir() and c.name.startswith("SARC") for c in children):
            return cur
        for c in children:
            if not c.is_dir():
                continue
            lname = c.name.lower()
            if "backup" in lname or lname in ("cache", "logs", "temp", "storage", "webview"):
                continue
            queue.append((c, depth + 1))
    return None


def get_backup_root(saves_container_dir: Path) -> Path:
    """Places backups neatly under <data>/7952987A/saves-editor-backups (or beside the saves folder)."""
    for parent in [saves_container_dir, *saves_container_dir.parents]:
        if parent.name.upper() == "7952987A":
            return parent / "saves-editor-backups"
    return saves_container_dir.parent / "saves-editor-backups"


@dataclass
class SaveSlotSummary:
    slot_code: str          # e.g. SARC0006
    container_name: str     # e.g. SARC0006~f3a9b6e1a0576ffc
    version_name: str       # e.g. v1, v1829
    version_dir: Path       # full path to v<N>
    title: str
    percent: float
    timestamp: int
    is_autosave: bool
    checksum_ok: bool
    header_ok: bool

    @property
    def formatted_time(self) -> str:
        try:
            return datetime.fromtimestamp(self.timestamp).strftime("%d.%m.%Y %H:%M")
        except Exception:
            return "—"

    @property
    def display_slot(self) -> str:
        return f"{self.slot_code} (Авто)" if self.is_autosave else self.slot_code


def list_save_slots(folder: Path) -> Tuple[Optional[Path], List[SaveSlotSummary]]:
    """Fast header-only scan of all SARC* slots in a folder."""
    container_dir = resolve_saves_container_dir(folder)
    if container_dir is None:
        return None, []

    slots: List[SaveSlotSummary] = []
    for entry in sorted(container_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_dir() or not entry.name.startswith("SARC"):
            continue
        vdirs = [
            d for d in entry.iterdir()
            if d.is_dir() and re.fullmatch(r"v\d+", d.name) and (d / "0").is_file()
        ]
        if not vdirs:
            continue
        vdirs.sort(key=lambda d: int(d.name[1:]))
        latest_vdir = vdirs[-1]
        f0_path = latest_vdir / "0"
        f1_path = latest_vdir / "1"
        try:
            with f0_path.open("rb") as fh:
                hdr_bytes = fh.read(xboxsave.HDR)
            h = xboxsave.parse_header(hdr_bytes)
            header_ok = f1_path.is_file() and f1_path.stat().st_size == xboxsave.SGH_SIZE
            slots.append(
                SaveSlotSummary(
                    slot_code=h.slot or entry.name.split("~", 1)[0],
                    container_name=entry.name,
                    version_name=latest_vdir.name,
                    version_dir=latest_vdir,
                    title=h.title,
                    percent=h.percent,
                    timestamp=h.time,
                    is_autosave=(h.slot == xboxsave.AUTOSAVE_SLOT),
                    checksum_ok=h.checksum_ok,
                    header_ok=header_ok,
                )
            )
        except Exception:
            continue

    # Sort newest first
    slots.sort(key=lambda s: s.timestamp, reverse=True)
    return container_dir, slots


@dataclass
class RelationshipInfo:
    value: int
    level: int
    cap: int
    lower_cap: int
    locked: bool
    disabled: bool


@dataclass
class CriminalProfileInfo:
    score: float
    level: int


@dataclass
class BodyPhysiqueInfo:
    muscle: int
    muscle_max: int
    weight: Optional[int]
    weight_max: int
    body_value: int
    look_muscle: Optional[int]
    look_weight: Optional[int]
    needs_repair: bool


@dataclass
class LoadedSave:
    summary: SaveSlotSummary
    raw_f0: bytes
    jsav: bytes
    money_scan: Dict[str, Any]
    relationship: RelationshipInfo
    profiles: Dict[str, CriminalProfileInfo] = field(default_factory=dict)
    physique: Dict[str, BodyPhysiqueInfo] = field(default_factory=dict)
    items_by_key: Dict[str, Dict[str, Any]] = field(default_factory=dict)


def format_profile_float(v: float) -> bytes:
    """Formats criminal profile score exactly as the game writes it (float32, 6 decimals, no -0.000000)."""
    f32 = struct.unpack("<f", struct.pack("<f", float(v)))[0]
    return b"%.6f" % (f32 if f32 != 0.0 else 0.0)


def describe_profile(score: float, level: int) -> str:
    """Human-readable label for a criminal profile score + breaking-point level."""
    if level >= 3:
        return "Неисправимый (Irredeemable)"
    if level == 2:
        return "На грани (Breaking Point)"
    if level == 1:
        return "Предупреждение (ур. 1)"
    if score >= 0.0:
        return "Профессионал (Professional)"
    if score > -40.0:
        return "Закалённый (Hardened)"
    if score > -80.0:
        return "Жестокий (Violent)"
    return "Психопат (Psycho)"


def _parse_hash_val(val: Any) -> Optional[int]:
    if isinstance(val, dict):
        val = val.get("$data")
    if isinstance(val, str):
        m = re.fullmatch(r"0x([0-9a-fA-F]{8})", val.strip())
        if m:
            return int(m.group(1), 16)
    return None


def _read_profiles_from_jsav(jsav: bytes) -> Dict[str, CriminalProfileInfo]:
    ents, secs, _, _, _ = money._load(jsav)
    sec_idx = money._sec(ents, SEC_CHAR)
    doc = json.loads(secs[sec_idx])
    char_obj = doc["$0x7a47cb05"][f"$0x{SEC_CHAR:08x}"]
    who_of = {h: who for who, h in CHAR_HASHES.items()}
    out: Dict[str, CriminalProfileInfo] = {}
    for entry in char_obj.get(K_SETS, []):
        if not isinstance(entry, dict):
            continue
        who = who_of.get(_parse_hash_val(entry.get(K_NAME)))
        if who and K_PROFILE in entry and K_PROFILE_LEVEL in entry:
            out[who] = CriminalProfileInfo(
                score=float(entry[K_PROFILE]),
                level=int(entry[K_PROFILE_LEVEL]),
            )
    return out


def _find_json_object_spans_in_array(sec_bytes: bytes, array_key: str) -> List[Tuple[int, int]]:
    """Returns exact (start, end) byte spans of top-level JSON objects inside `"array_key": [ {...}, {...} ]`."""
    m = re.search(rb'"' + re.escape(array_key.encode("ascii")) + rb'"\s*:\s*\[', sec_bytes)
    if not m:
        raise ValueError(f"Не найден массив {array_key} в секции PlayerCharacter.")
    i = m.end()
    n = len(sec_bytes)
    spans: List[Tuple[int, int]] = []
    in_str = False
    esc = False
    depth = 0
    obj_start = -1
    while i < n:
        ch = sec_bytes[i]
        if in_str:
            if esc:
                esc = False
            elif ch == 92:  # '\\'
                esc = True
            elif ch == 34:  # '"'
                in_str = False
        else:
            if ch == 34:
                in_str = True
            elif ch == 123:  # '{'
                if depth == 0:
                    obj_start = i
                depth += 1
            elif ch == 125:  # '}'
                depth -= 1
                if depth == 0 and obj_start >= 0:
                    spans.append((obj_start, i + 1))
                    obj_start = -1
            elif ch == 93 and depth == 0:  # ']'
                break
        i += 1
    return spans


def _patch_profiles_jsav(
    jsav: bytes,
    profile_edits: Dict[str, Tuple[float, int]],
) -> Tuple[bytes, List[str]]:
    """In-place patches criminal profile score ($0x177caa16) and level ($0x5a5b3473) for lucia/jason."""
    if not profile_edits:
        return jsav, []

    ents, secs, gaps, head, tail = money._load(jsav)
    sec_idx = money._sec(ents, SEC_CHAR)
    sec = secs[sec_idx]
    cur_profiles = _read_profiles_from_jsav(jsav)
    who_of = {h: who for who, h in CHAR_HASHES.items()}
    names_ru = {"lucia": "Люсия", "jason": "Джейсон"}

    spans = _find_json_object_spans_in_array(sec, K_SETS)
    replacements: List[Tuple[int, int, bytes]] = []
    changes_log: List[str] = []

    for obj_s, obj_e in spans:
        chunk = sec[obj_s:obj_e]
        try:
            entry = json.loads(chunk)
        except Exception:
            continue
        who = who_of.get(_parse_hash_val(entry.get(K_NAME)))
        if not who or who not in profile_edits:
            continue

        new_score, new_level = profile_edits[who]
        if not (PROFILE_MIN <= new_score <= PROFILE_MAX):
            raise ValueError(f"Криминальный профиль ({names_ru[who]}) должен быть от {PROFILE_MIN:g} до +{PROFILE_MAX:g}.")
        if not (0 <= new_level <= 3):
            raise ValueError(f"Уровень криминального профиля ({names_ru[who]}) должен быть от 0 до 3.")

        cur = cur_profiles.get(who)
        if cur is None:
            raise ValueError(f"Не найдены поля криминального профиля для персонажа {names_ru[who]}.")

        # Match score token
        new_score_tok = format_profile_float(new_score)
        m_score = list(re.finditer(rb'"' + re.escape(K_PROFILE.encode("ascii")) + rb'"\s*:\s*(-?[0-9]+(?:\.[0-9]+)?)(?=[,\}\s])', chunk))
        if len(m_score) != 1:
            raise ValueError(f"Не удалось однозначно найти поле профиля {K_PROFILE} для {names_ru[who]}.")
        old_score_tok = m_score[0].group(1)
        if old_score_tok != new_score_tok:
            s_a, s_b = m_score[0].span(1)
            replacements.append((obj_s + s_a, obj_s + s_b, new_score_tok))
            changes_log.append(
                f"Крим. профиль ({names_ru[who]}): {float(old_score_tok):.2f} -> {float(new_score_tok):.2f}"
            )

        # Match breaking-point level token
        new_lvl_tok = str(int(new_level)).encode("ascii")
        m_lvl = list(re.finditer(rb'"' + re.escape(K_PROFILE_LEVEL.encode("ascii")) + rb'"\s*:\s*([0-9]+)(?=[,\}\s])', chunk))
        if len(m_lvl) != 1:
            raise ValueError(f"Не удалось однозначно найти уровень профиля {K_PROFILE_LEVEL} для {names_ru[who]}.")
        old_lvl_tok = m_lvl[0].group(1)
        if old_lvl_tok != new_lvl_tok:
            l_a, l_b = m_lvl[0].span(1)
            replacements.append((obj_s + l_a, obj_s + l_b, new_lvl_tok))
            changes_log.append(
                f"Уровень крим. профиля ({names_ru[who]}): {int(old_lvl_tok)} -> {int(new_lvl_tok)}"
            )

    if not replacements:
        return jsav, []

    # Apply from right to left so earlier byte offsets stay valid
    for a, b, new_tok in sorted(replacements, key=lambda x: -x[0]):
        sec = sec[:a] + new_tok + sec[b:]

    json.loads(sec)
    secs[sec_idx] = sec
    new_jsav = money._rebuild(head, ents, secs, gaps, tail, len(jsav))
    xboxsave.check_jsav(new_jsav)
    return new_jsav, changes_log


def _read_relationship_from_jsav(jsav: bytes) -> RelationshipInfo:
    ents, secs, _, _, _ = money._load(jsav)
    sec_idx = money._sec(ents, SEC_CHAR)
    doc = json.loads(secs[sec_idx])
    char_obj = doc["$0x7a47cb05"][f"$0x{SEC_CHAR:08x}"]
    return RelationshipInfo(
        value=int(char_obj[K_REL]),
        level=int(char_obj[K_REL_LEVEL]),
        cap=int(char_obj[K_REL_CAP]),
        lower_cap=int(char_obj[K_REL_LOW]),
        locked=bool(char_obj[K_REL_LOCKED]),
        disabled=bool(char_obj[K_REL_OFF]),
    )


def _replace_top_json_scalar(sec_bytes: bytes, key: str, expected_raw: bytes, new_raw: bytes) -> bytes:
    """In-place replacement of a scalar field inside the PlayerCharacter JSON object."""
    pat = re.compile(rb'"' + re.escape(key.encode("ascii")) + rb'"\s*:\s*(' + re.escape(expected_raw) + rb')(?=[,\}\s])')
    matches = list(pat.finditer(sec_bytes))
    if len(matches) != 1:
        raise ValueError(f"Не удалось однозначно найти поле {key} в секции PlayerCharacter (найдено: {len(matches)})")
    m = matches[0]
    s, e = m.span(1)
    return sec_bytes[:s] + new_raw + sec_bytes[e:]


def _patch_relationship_jsav(
    jsav: bytes,
    new_value: int,
    new_level: int,
    unlock_if_locked: bool = False,
) -> Tuple[bytes, List[str]]:
    ents, secs, gaps, head, tail = money._load(jsav)
    sec_idx = money._sec(ents, SEC_CHAR)
    rel = _read_relationship_from_jsav(jsav)

    if (rel.locked or rel.disabled) and not unlock_if_locked:
        raise ValueError(
            "Отношения заблокированы или отключены сюжетом на этом этапе. "
            "Отметьте опцию «Снять сюжетную блокировку», если всё равно хотите их изменить."
        )

    low, high = rel.lower_cap, rel.cap
    if not (low <= new_value <= high):
        raise ValueError(f"Очки отношений должны быть в диапазоне от {low} до {high}.")
    if not (0 <= new_level <= 3):
        raise ValueError("Уровень отношений в файле должен быть от 0 до 3 (в игре 1/4 – 4/4).")

    sec = secs[sec_idx]
    changes_log: List[str] = []

    if new_value != rel.value:
        sec = _replace_top_json_scalar(sec, K_REL, str(rel.value).encode("ascii"), str(new_value).encode("ascii"))
        changes_log.append(f"Отношения: {rel.value} -> {new_value}")

    if new_level != rel.level:
        sec = _replace_top_json_scalar(sec, K_REL_LEVEL, str(rel.level).encode("ascii"), str(new_level).encode("ascii"))
        changes_log.append(f"Уровень отношений: {rel.level + 1}/4 -> {new_level + 1}/4")

    if unlock_if_locked and rel.locked:
        sec = _replace_top_json_scalar(sec, K_REL_LOCKED, b"true", b"false")
        changes_log.append("relationshipLocked: true -> false")

    if unlock_if_locked and rel.disabled:
        sec = _replace_top_json_scalar(sec, K_REL_OFF, b"true", b"false")
        changes_log.append("relationshipDisabled: true -> false")

    if not changes_log:
        return jsav, []

    # Validate JSON parses cleanly before rebuilding JSAV
    json.loads(sec)
    secs[sec_idx] = sec
    new_jsav = money._rebuild(head, ents, secs, gaps, tail, len(jsav))
    xboxsave.check_jsav(new_jsav)
    return new_jsav, changes_log


def _read_physique_from_jsav(jsav: bytes) -> Dict[str, BodyPhysiqueInfo]:
    info = levels.read(jsav)
    if info.get("problem"):
        return {}
    out: Dict[str, BodyPhysiqueInfo] = {}
    for ch in info.get("characters", []):
        who = ch["key"]
        m = ch["levels"]["muscle"]
        w = ch.get("weight")
        b = ch.get("body")
        look = (b or {}).get("look") or {}
        out[who] = BodyPhysiqueInfo(
            muscle=int(m["value"]),
            muscle_max=int(m["max"]),
            weight=int(w["value"]) if w is not None else None,
            weight_max=int(w["max"]) if w is not None else 3,
            body_value=int(m["progress"]),
            look_muscle=look.get("muscle"),
            look_weight=look.get("weight"),
            needs_repair=bool((b or {}).get("needsRepair", False)),
        )
    return out


def load_slot(summary: SaveSlotSummary) -> LoadedSave:
    """Decrypts and parses a save slot's money, relationship, criminal profile, and body physique."""
    keys = get_keys()
    raw_f0 = (summary.version_dir / "0").read_bytes()
    jsav, _ = xboxsave.decode(raw_f0, keys, check_tag=True)
    mscan = money.scan(jsav)
    rel = _read_relationship_from_jsav(jsav)
    profiles = _read_profiles_from_jsav(jsav)
    physique = _read_physique_from_jsav(jsav)

    items_by_key: Dict[str, Dict[str, Any]] = {}
    for it in mscan.get("items", []):
        kind = it["kind"]
        inv = it["inv"]
        if kind == "cash":
            key = "lucia_cash" if inv == 0 else "jason_cash"
        elif kind == "bank":
            key = "bank"
        elif kind == "savings":
            key = "savings"
        elif kind == "stash":
            key = "stash"
        else:
            continue
        items_by_key[key] = it

    return LoadedSave(
        summary=summary,
        raw_f0=raw_f0,
        jsav=jsav,
        money_scan=mscan,
        relationship=rel,
        profiles=profiles,
        physique=physique,
        items_by_key=items_by_key,
    )


def _make_money_change(it: Dict[str, Any], new_value: int, tier: Optional[str] = None) -> Dict[str, Any]:
    ch: Dict[str, Any] = {k: it[k] for k in ("inv", "idx", "type", "kind", "value")}
    ch["newValue"] = int(new_value)
    if tier is not None:
        ch["tier"] = tier
    return ch


def create_slot_backup(summary: SaveSlotSummary) -> Path:
    """Creates a timestamped backup of the slot's version directory before overwriting."""
    saves_dir = summary.version_dir.parent.parent
    backup_root = get_backup_root(saves_dir)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = backup_root / f"{summary.slot_code}_{summary.version_name}_{stamp}"
    suffix = 1
    while dest.exists():
        dest = backup_root / f"{summary.slot_code}_{summary.version_name}_{stamp}_{suffix}"
        suffix += 1
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(summary.version_dir, dest)
    return dest


def list_slot_backups(summary: SaveSlotSummary) -> List[Path]:
    """Lists existing editor backups for a given slot, newest first."""
    saves_dir = summary.version_dir.parent.parent
    backup_root = get_backup_root(saves_dir)
    if not backup_root.is_dir():
        return []
    prefix = f"{summary.slot_code}_"
    items = [p for p in backup_root.iterdir() if p.is_dir() and p.name.startswith(prefix) and (p / "0").is_file()]
    items.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return items


def restore_slot_backup(summary: SaveSlotSummary, backup_dir: Path) -> None:
    """Restores files 0 and 1 from a backup directory into the slot version directory."""
    src0 = backup_dir / "0"
    src1 = backup_dir / "1"
    if not src0.is_file() or not src1.is_file():
        raise ValueError("В выбранном бэкапе отсутствуют файлы 0 и 1.")
    # Verify backup before restoring
    keys = get_keys()
    b0 = src0.read_bytes()
    b1 = src1.read_bytes()
    xboxsave.decode(b0, keys, check_tag=True)
    if not xboxsave.check_save_game_header(b1, b0):
        raise ValueError("Проверка целостности файла 1 в бэкапе не прошла.")

    _atomic_write(summary.version_dir / "0", b0)
    _atomic_write(summary.version_dir / "1", b1)


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp_edit")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def apply_and_save(
    loaded: LoadedSave,
    *,
    lucia_cash: Optional[int] = None,
    jason_cash: Optional[int] = None,
    bank_amount: Optional[int] = None,
    upgrade_bank_to_black: bool = False,
    savings_amount: Optional[int] = None,
    stash_amount: Optional[int] = None,
    rel_value: Optional[int] = None,
    rel_level: Optional[int] = None,
    rel_unlock: bool = False,
    lucia_profile: Optional[Tuple[float, int]] = None,
    jason_profile: Optional[Tuple[float, int]] = None,
    lucia_body: Optional[Tuple[int, Optional[int]]] = None,
    jason_body: Optional[Tuple[int, Optional[int]]] = None,
    status_cb: Optional[Callable[[str], None]] = None,
    dry_run_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Applies money & relationship changes, verifies full cryptographic integrity, backs up, and writes files 0 & 1."""
    def emit(msg: str) -> None:
        if status_cb:
            status_cb(msg)

    keys = get_keys()
    jsav = loaded.jsav
    summary_log: List[str] = []

    # 1. Build money patch list
    money_changes: List[Dict[str, Any]] = []
    if lucia_cash is not None and "lucia_cash" in loaded.items_by_key:
        it = loaded.items_by_key["lucia_cash"]
        if lucia_cash != it["value"]:
            money_changes.append(_make_money_change(it, lucia_cash))
            summary_log.append(f"Наличные Люсии: {it['value']:,} -> {lucia_cash:,}")

    if jason_cash is not None and "jason_cash" in loaded.items_by_key:
        it = loaded.items_by_key["jason_cash"]
        if jason_cash != it["value"]:
            money_changes.append(_make_money_change(it, jason_cash))
            summary_log.append(f"Наличные Джейсона: {it['value']:,} -> {jason_cash:,}")

    if "bank" in loaded.items_by_key:
        it = loaded.items_by_key["bank"]
        want_tier = "black" if (upgrade_bank_to_black and it.get("tier") != "black") else None
        target_bank = it["value"] if bank_amount is None else bank_amount
        if target_bank != it["value"] or want_tier is not None:
            money_changes.append(_make_money_change(it, target_bank, tier=want_tier))
            if want_tier:
                summary_log.append(f"Лимит BuckMe: {it.get('tier')} -> black ($2,000,000)")
            if target_bank != it["value"]:
                summary_log.append(f"Банк BuckMe: {it['value']:,} -> {target_bank:,}")

    if savings_amount is not None and "savings" in loaded.items_by_key:
        it = loaded.items_by_key["savings"]
        if savings_amount != it["value"]:
            money_changes.append(_make_money_change(it, savings_amount))
            summary_log.append(f"Сбережения: {it['value']:,} -> {savings_amount:,}")

    if stash_amount is not None and "stash" in loaded.items_by_key:
        it = loaded.items_by_key["stash"]
        if stash_amount != it["value"]:
            money_changes.append(_make_money_change(it, stash_amount))
            summary_log.append(f"Заначка: {it['value']:,} -> {stash_amount:,}")

    if money_changes:
        emit("Применение изменений денег (инвентарь, статистика, BuckMe)...")
        jsav, _mlog = money.patch(jsav, money_changes)

    # 2. Apply relationship changes
    if rel_value is not None or rel_level is not None or rel_unlock:
        emit("Применение изменений отношений...")
        cur_rel = loaded.relationship
        target_val = cur_rel.value if rel_value is None else int(rel_value)
        target_lvl = cur_rel.level if rel_level is None else int(rel_level)
        jsav, rlog = _patch_relationship_jsav(jsav, target_val, target_lvl, unlock_if_locked=rel_unlock)
        summary_log.extend(rlog)

    # 2b. Apply criminal profile changes (Lucia / Jason)
    prof_edits: Dict[str, Tuple[float, int]] = {}
    if lucia_profile is not None:
        prof_edits["lucia"] = lucia_profile
    if jason_profile is not None:
        prof_edits["jason"] = jason_profile
    if prof_edits:
        emit("Применение изменений криминального профиля...")
        jsav, plog = _patch_profiles_jsav(jsav, prof_edits)
        summary_log.extend(plog)

    # 2c. Apply body physique changes (muscle & fat/weight for Lucia / Jason)
    body_choice: Dict[str, Dict[str, int]] = {}
    names_ru = {"lucia": "Люсия", "jason": "Джейсон"}
    for who, pair in (("lucia", lucia_body), ("jason", jason_body)):
        if pair is None or who not in loaded.physique:
            continue
        cur_b = loaded.physique[who]
        want_m, want_w = pair
        changed_m = want_m != cur_b.muscle
        changed_w = (want_w is not None and cur_b.weight is not None and want_w != cur_b.weight)
        if changed_m or changed_w or cur_b.needs_repair:
            c_dict: Dict[str, int] = {"muscle": int(want_m)}
            if want_w is not None and cur_b.weight is not None:
                c_dict["weight"] = int(want_w)
            body_choice[who] = c_dict

    if body_choice:
        emit("Применение параметров тела (мышцы и жир)...")
        jsav, blog = levels.apply(jsav, body_choice)
        for entry in blog:
            lbl = entry.get("label", "")
            lbl_ru = (
                lbl.replace("Strength level", "Мышцы")
                .replace("Weight level", "Жир / вес")
                .replace("(Lucia)", f"({names_ru['lucia']})")
                .replace("(Jason)", f"({names_ru['jason']})")
            )
            summary_log.append(f"{lbl_ru}: {entry['from']} -> {entry['to']}")

    if not summary_log:
        return {"changed": False, "log": ["Изменений не обнаружено."], "backup": None}

    # 3. Re-pack ASAV v2 (file 0) + Xbox Save Game Header (file 1)
    emit("Сжатие LZ4, шифрование AES-256-CTR и расчёт подписей...")
    new_f0 = xboxsave.encode(jsav, loaded.raw_f0, keys)
    new_f1 = xboxsave.save_game_header(new_f0)

    # 4. Full independent verification before writing anything to disk
    emit("Проверка целостности нового сохранения...")
    ver_jsav, ver_h = xboxsave.decode(new_f0, keys, check_tag=True)
    if not ver_h.checksum_ok or not xboxsave.check_save_game_header(new_f1, new_f0):
        raise RuntimeError("Проверка целостности нового файла сохранения не пройдена!")
    ver_money = money.scan(ver_jsav)
    ver_rel = _read_relationship_from_jsav(ver_jsav)
    ver_profiles = _read_profiles_from_jsav(ver_jsav)
    ver_physique = _read_physique_from_jsav(ver_jsav)

    # 5. Backup + atomic write
    if dry_run_dir is not None:
        dry_run_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write(dry_run_dir / "0", new_f0)
        _atomic_write(dry_run_dir / "1", new_f1)
        backup_path = None
    else:
        emit("Создание резервной копии и запись файлов сохранения...")
        backup_path = create_slot_backup(loaded.summary)
        _atomic_write(loaded.summary.version_dir / "0", new_f0)
        _atomic_write(loaded.summary.version_dir / "1", new_f1)

    emit("Готово!")
    return {
        "changed": True,
        "log": summary_log,
        "backup": str(backup_path) if backup_path else None,
        "verified_money": ver_money,
        "verified_relationship": ver_rel,
        "verified_profiles": ver_profiles,
        "verified_physique": ver_physique,
        "file0_size": len(new_f0),
        "file1_size": len(new_f1),
    }
