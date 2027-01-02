#!/usr/bin/env python3
"""MediaHub system setup manager.

This module is intentionally separate from the FastAPI application.  MediaHub itself can
be installed alone; optional media-stack components are installed later from the web UI.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import urllib.error
import urllib.request
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

STATE_DIR = Path("/var/lib/mediahub/setup")
STATE_FILE = STATE_DIR / "state.json"
LOG_FILE = STATE_DIR / "install.log"
LOCK_FILE = STATE_DIR / "install.lock"
ENV_FILE = Path("/etc/mediahub.env")
STORAGE_CONFIG_FILE = STATE_DIR / "storage.json"
STORAGE_REQUEST_FILE = STATE_DIR / "storage-request.json"
WORKSPACE_STORAGE_FILE = STATE_DIR / "workspace-storage.json"
WORKSPACE_PREPARE_FILE = STATE_DIR / "workspace-prepare.json"
FSTAB_FILE = Path("/etc/fstab")
FSTAB_BEGIN = "# BEGIN MEDIAHUB STORAGE"
FSTAB_END = "# END MEDIAHUB STORAGE"
WORKSPACE_FSTAB_BEGIN = "# BEGIN MEDIAHUB WORKSPACE"
WORKSPACE_FSTAB_END = "# END MEDIAHUB WORKSPACE"
BRANCH_ROOT = Path("/mnt/mediahub-disks")

RECOMMENDED = ["storage", "qbittorrent", "prowlarr", "radarr", "sonarr", "automation"]

COMPONENT_META = {
    "storage": {"title": "Хранилище", "description": "Структура фильмов, сериалов, аниме и входящих загрузок.", "port": None},
    "qbittorrent": {"title": "qBittorrent", "description": "Торрент-клиент и очередь загрузок.", "port": 8080},
    "prowlarr": {"title": "Prowlarr", "description": "Единый менеджер индексаторов и источников.", "port": 9696},
    "radarr": {"title": "Radarr", "description": "Автоматизация фильмов.", "port": 7878},
    "sonarr": {"title": "Sonarr", "description": "Автоматизация сериалов и аниме.", "port": 8989},
    "automation": {"title": "Автоматизация MediaHub", "description": "Кэш, обновление локальной библиотеки и Organizer.", "port": None},
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_state_dir() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)


def write_state(**kwargs) -> None:
    ensure_state_dir()
    current = {}
    try:
        current = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass
    current.update(kwargs)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


def read_state() -> Dict:
    ensure_state_dir()
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"running": False, "component": "", "progress": 0, "ok": None, "message": ""}


def log(message: str) -> None:
    ensure_state_dir()
    stamp = datetime.now().strftime("%H:%M:%S")
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(f"[{stamp}] {message}\n")
        f.flush()
    print(message, flush=True)


def log_tail(lines: int = 180) -> str:
    try:
        data = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(data[-lines:])
    except Exception:
        return ""


def run(cmd, *, check=True, env=None, cwd=None) -> subprocess.CompletedProcess:
    shown = " ".join(str(x) for x in cmd)
    log(f"$ {shown}")
    p = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=cwd)
    if p.stdout:
        for line in p.stdout.rstrip().splitlines():
            log(line)
    if check and p.returncode != 0:
        raise RuntimeError(f"Команда завершилась с кодом {p.returncode}: {shown}")
    return p


def read_env_file() -> Dict[str, str]:
    out: Dict[str, str] = {}
    if ENV_FILE.exists():
        for raw in ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def media_root() -> Path:
    return Path(read_env_file().get("MEDIA_ROOT", "/mnt/media"))


def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(path)


def load_storage_config() -> Dict:
    return _load_json(STORAGE_CONFIG_FILE, {})


def queue_storage_request(payload: Dict) -> None:
    ensure_state_dir()
    _save_json(STORAGE_REQUEST_FILE, payload)


def queue_workspace_prepare(disk: str, confirmation: str) -> Dict:
    """Зафиксировать точный диск для очистки после проверки текущего оборудования."""
    if disk != confirmation or not disk.startswith("/dev/"):
        raise ValueError("Для очистки введите точный путь выбранного диска")
    if WORKSPACE_STORAGE_FILE.exists():
        raise ValueError("Файловый том уже закреплён. Сначала проверьте его данные и настройку")
    row = next((x for x in _disk_rows() if x["path"] == disk), None)
    if not row or not row.get("eligible"):
        raise ValueError("Диск занят, защищён или недоступен для подготовки")
    fingerprint = {"size": row["size"], "serial": row.get("serial") or "",
                   "partitions": [(p["path"], p.get("uuid") or "", p.get("fstype") or "", p["size"])
                                  for p in row.get("partitions", [])]}
    payload = {"disk": disk, "fingerprint": fingerprint, "confirm": "ERASE"}
    ensure_state_dir()
    _save_json(WORKSPACE_PREPARE_FILE, payload)
    return {"disk": disk, "sizeText": row.get("sizeText") or _human_bytes(row["size"])}


def _run_json(cmd: List[str]) -> Dict:
    try:
        p = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=12)
        if p.returncode == 0 and p.stdout.strip():
            return json.loads(p.stdout)
    except Exception:
        pass
    return {}


def _lsblk_data() -> Dict:
    cols = "NAME,KNAME,PATH,TYPE,SIZE,FSTYPE,MOUNTPOINTS,MODEL,SERIAL,ROTA,RM,RO,UUID,PARTUUID,PKNAME"
    data = _run_json(["lsblk", "-J", "-b", "-o", cols])
    if data.get("blockdevices"):
        return data
    # Older util-linux versions may not support MOUNTPOINTS.
    cols = "NAME,KNAME,PATH,TYPE,SIZE,FSTYPE,MOUNTPOINT,MODEL,SERIAL,ROTA,RM,RO,UUID,PARTUUID,PKNAME"
    return _run_json(["lsblk", "-J", "-b", "-o", cols])


def _walk_nodes(node: Dict):
    yield node
    for child in node.get("children") or []:
        yield from _walk_nodes(child)


def _mounts_for_node(node: Dict) -> List[str]:
    raw = node.get("mountpoints")
    if raw is None:
        raw = [node.get("mountpoint")]
    elif isinstance(raw, str):
        raw = [raw]
    return [str(x) for x in (raw or []) if x not in (None, "")]


def _human_bytes(value: int) -> str:
    n = float(value or 0)
    for unit in ["B", "KB", "MB", "GB", "TB", "PB"]:
        if n < 1024 or unit == "PB":
            return f"{n:.1f} {unit}" if unit not in {"B", "KB"} else f"{n:.0f} {unit}"
        n /= 1024
    return str(value)


def _system_disk_paths() -> Set[str]:
    out: Set[str] = set()
    for target in ["/", "/boot", "/boot/efi"]:
        try:
            src = subprocess.check_output(["findmnt", "-rn", "-o", "SOURCE", target], text=True, timeout=4).strip()
        except Exception:
            continue
        if not src.startswith("/dev/"):
            continue
        src = os.path.realpath(src)
        try:
            p = subprocess.run(["lsblk", "-srno", "PATH,TYPE", src], text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
            for line in (p.stdout or "").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[-1] == "disk":
                    out.add(parts[0])
        except Exception:
            pass
    return out


def _media_layout():
    """Read-only: also recognise pools assembled outside the MediaHub wizard."""
    cfg = load_storage_config()
    root = str(media_root().resolve())
    paths = {str(b['mountpoint']) for b in cfg.get('branches', []) if b.get('mountpoint')}
    manual = False
    uncertain = False
    live = False
    def parse(value):
        nonlocal uncertain
        for item in value.split(':'):
            item = re.sub(r'=(RW|RO|NC)(,.*)?$', '', item)
            if item.startswith('/') and not any(c in item for c in '*?[]{}\\'):
                paths.add(os.path.normpath(item))
            else:
                uncertain = True
    try:
        for line in Path('/etc/fstab').read_text().splitlines():
            row = line.split()
            if len(row) >= 3 and not row[0].startswith('#') and row[1] == root and 'mergerfs' in row[2]:
                manual = True
                parse(row[0])
        for line in Path('/proc/self/mountinfo').read_text().splitlines():
            left, right = line.split(' - ', 1)
            if left.split()[4] == root and 'mergerfs' in right.split()[0]:
                live = True
                try:
                    raw = os.getxattr(os.path.join(root,'.mergerfs'),'user.mergerfs.srcmounts').decode()
                    if raw: parse(raw)
                except (OSError, UnicodeError, AttributeError):
                    pass
    except (OSError, ValueError, IndexError):
        uncertain = True
    return sorted(paths), (manual or live) and not cfg.get('branches'), uncertain or (live and not paths)


def _disk_rows() -> List[Dict]:
    data = _lsblk_data()
    system_paths = _system_disk_paths()
    cfg = load_storage_config()
    branches, _, uncertain = _media_layout()
    missing_branch = any(not os.path.ismount(b) for b in branches)
    member_uuids: Set[str] = {str(x.get("uuid", "")) for x in cfg.get("branches", []) if x.get("uuid")}
    workspace_cfg = _load_json(WORKSPACE_STORAGE_FILE, {})
    workspace_source = str(workspace_cfg.get("source") or "") if isinstance(workspace_cfg, dict) else ""
    workspace_uuid = workspace_source[5:] if workspace_source.startswith("UUID=") else ""
    workspace_device = workspace_source.split("[", 1)[0] if workspace_source.startswith("/dev/") else ""
    rows: List[Dict] = []
    critical_mounts = {"/", "/boot", "/boot/efi", "/usr", "/var", "/opt"}
    for disk in data.get("blockdevices") or []:
        if disk.get("type") != "disk":
            continue
        nodes = list(_walk_nodes(disk))
        mounts = sorted({m for n in nodes for m in _mounts_for_node(n)})
        fstypes = sorted({str(n.get("fstype")) for n in nodes if n.get("fstype")})
        uuids = {str(n.get("uuid")) for n in nodes if n.get("uuid")}
        disk_path = disk.get("path") or ("/dev/" + str(disk.get("name") or ""))
        system = disk_path in system_paths or any(m in critical_mounts or m.startswith("/boot/") for m in mounts)
        swap = any(str(n.get("fstype") or "").lower() == "swap" for n in nodes)
        active_stack = any(str(n.get("type") or "").lower() in {"lvm","crypt","raid0","raid1","raid4","raid5","raid6","raid10","md"} for n in nodes if n is not disk)
        pool_member = bool(uuids & member_uuids) or any(
            m != "/" and (b == m or b.startswith(m.rstrip("/") + "/")) for m in mounts for b in branches)
        workspace_member = bool((workspace_uuid and workspace_uuid in uuids) or
                                (workspace_device and any((n.get("path") or "") == workspace_device for n in nodes)))
        mounted = bool(mounts)
        readonly = bool(int(disk.get("ro") or 0))
        removable = bool(int(disk.get("rm") or 0))
        device_present = Path(disk_path).exists()
        device_writable = device_present and os.access(disk_path, os.W_OK)
        partitions = [
            {
                "path": n.get("path") or ("/dev/" + str(n.get("name") or "")),
                "type": n.get("type") or "",
                "size": int(n.get("size") or 0),
                "fstype": n.get("fstype") or "",
                "uuid": n.get("uuid") or "",
                "mounts": _mounts_for_node(n),
            }
            for n in nodes if n is not disk
        ]
        reasons = []
        if system: reasons.append("системный диск")
        if missing_branch: reasons.append("не все ветки медиатеки подключены")
        if uncertain: reasons.append("состав медиатеки не подтверждён")
        if pool_member: reasons.append("уже в MediaPool")
        if workspace_member: reasons.append("уже в личных файлах")
        if mounted and not pool_member: reasons.append("есть смонтированные разделы")
        if swap: reasons.append("используется swap")
        if active_stack and not system: reasons.append("активный LVM/RAID/шифрованный том")
        if readonly: reasons.append("только чтение")
        if not device_present: reasons.append("устройство не передано в /dev")
        elif not device_writable: reasons.append("нет доступа на запись")
        eligible = not (uncertain or missing_branch or system or pool_member or workspace_member or mounted or swap or active_stack or readonly) and device_present and device_writable
        rows.append({
            "name": disk.get("name") or "",
            "path": disk_path,
            "size": int(disk.get("size") or 0),
            "sizeText": _human_bytes(int(disk.get("size") or 0)),
            "model": (disk.get("model") or "").strip(),
            "serial": (disk.get("serial") or "").strip(),
            "rotational": bool(int(disk.get("rota") or 0)),
            "removable": removable,
            "readonly": readonly,
            "devicePresent": device_present,
            "deviceWritable": device_writable,
            "system": system,
            "poolMember": pool_member,
            "workspaceMember": workspace_member,
            "mounted": mounted,
            "eligible": eligible,
            "warning": ", ".join(reasons),
            "mounts": mounts,
            "filesystems": fstypes,
            "partitions": partitions,
            "hasExistingLayout": len(nodes) > 1 or bool(fstypes),
        })
    return rows


def _mount_stats(path: Path) -> Dict:
    try:
        st = os.statvfs(path)
        total = int(st.f_blocks * st.f_frsize)
        free = int(st.f_bavail * st.f_frsize)
        return {"total": total, "free": free, "used": max(0, total - free), "percent": round((1 - free / total) * 100, 1) if total else 0}
    except Exception:
        return {"total": 0, "free": 0, "used": 0, "percent": 0}


def storage_overview() -> Dict:
    cfg = load_storage_config()
    mountpoint = Path(cfg.get("mountpoint") or media_root())
    mounted = subprocess.run(["findmnt", "-rn", "-M", str(mountpoint)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    paths, external, uncertain = _media_layout()
    branches = []
    for b in cfg.get("branches", []):
        bb = dict(b)
        bp = Path(bb.get("mountpoint") or "/nonexistent")
        bb["mounted"] = subprocess.run(["findmnt", "-rn", "-M", str(bp)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        bb["stats"] = _mount_stats(bp) if bb["mounted"] else {"total":0,"free":0,"used":0,"percent":0}
        branches.append(bb)
    return {
        "externalPool": external, "layoutUnknown": uncertain,
        "configured": bool(cfg.get("type") == "mergerfs" and branches),
        "type": cfg.get("type") or "",
        "name": cfg.get("name") or "MediaPool",
        "mountpoint": str(mountpoint),
        "mounted": mounted,
        "reserveGb": int(cfg.get("reserve_gb") or 20),
        "pending": bool(cfg.get("pending")),
        "branches": branches,
        "stats": _mount_stats(mountpoint) if mounted else {"total":0,"free":0,"used":0,"percent":0},
        "disks": _disk_rows(),
        "container": host_info().get("container", False),
        "virtualization": host_info().get("virtualization", ""),
        "databasePath": read_env_file().get("MEDIAHUB_CACHE_DB", "/var/lib/mediahub/cache.db"),
    }


def _workspace_mount(path: Path) -> Tuple[str, str]:
    """Определить точку и источник смонтированного тома для личных файлов."""
    try:
        p = subprocess.run(["findmnt", "-rn", "-T", str(path), "-o", "TARGET,SOURCE,UUID"], text=True,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
        if p.returncode == 0 and p.stdout.strip():
            parts = p.stdout.strip().split()
            if len(parts) >= 2:
                return parts[0], "UUID=" + parts[2] if len(parts) >= 3 and parts[2] != "-" else parts[1]
    except Exception:
        pass
    return "", ""


def workspace_disk_inventory(disks: List[Dict], root: Path | None, media: Path) -> List[Dict]:
    """Разметить видимые диски по назначению и выделить подходящие файловые тома."""
    media_source = _workspace_mount(media)[1].split("[", 1)[0]
    system_source = _workspace_mount(Path("/"))[1].split("[", 1)[0]
    branch_sources = {_workspace_mount(Path(b["mountpoint"]))[1].split("[", 1)[0]
                      for b in ({"mountpoint": path} for path in _media_layout()[0])}
    blocked = {media_source, system_source} | branch_sources
    paths, _, uncertain = _media_layout()
    result = []
    for disk in disks:
        choices = []
        if not (uncertain or disk.get("system") or disk.get("poolMember") or disk.get("workspaceMember") or disk.get("readonly")):
            parts = disk.get("partitions") or []
            volumes = parts + [{"path": disk.get("path"), "size": disk.get("size"),
                                "fstype": (disk.get("filesystems") or [""])[0], "mounts": disk.get("mounts") or []}]
            seen = set()
            for part in volumes:
                for mount in part.get("mounts") or []:
                    if mount in seen or not mount.startswith(("/mnt/", "/srv/")):
                        continue
                    seen.add(mount)
                    mounted_at, source = _workspace_mount(Path(mount))
                    source_device = source.split("[", 1)[0]
                    path = Path(mount)
                    if (mounted_at == mount and source and source_device not in blocked and path != media
                            and path not in media.parents and media not in path.parents):
                        choices.append({"mount": mount, "partition": part.get("path") or disk.get("path"),
                                        "size": int(part.get("size") or 0), "filesystem": part.get("fstype") or ""})
        if disk.get("system"):
            role = "system"
        elif disk.get("poolMember") or str(media) in disk.get("mounts", []):
            role = "media"
        elif disk.get("workspaceMember") or (root and str(root) in disk.get("mounts", [])):
            role = "workspace"
        elif choices:
            role = "available"
        elif disk.get("mounted"):
            role = "other"
        else:
            role = "unmounted"
        mount_list = sorted(m for m in disk.get("mounts", []) if m.startswith(("/mnt/", "/srv/")))
        if set(mount_list).intersection(paths) and role != "system":
            role = "media"
        result.append({**disk, "workspaceMounts": choices if role == "available" else [],
                       "workspaceRole": role, "volumeUsage": [
                           {"mount": m, **_mount_stats(Path(m))} for m in mount_list]})
    return result


def workspace_storage_status(include_candidates: bool = True) -> Dict:
    """Показать разделение томов и остановить Workspace при подмене или пропаже тома."""
    cfg = _load_json(WORKSPACE_STORAGE_FILE, {})
    if not isinstance(cfg, dict):
        cfg = {}
    root = Path(cfg["root"]) if cfg.get("root") else None
    mount, source = _workspace_mount(root) if root else ("", "")
    marker = root / ".mediahub-workspace" if root else None
    try:
        marker_ok = bool(marker and not marker.is_symlink() and marker.read_text(encoding="utf-8") == cfg.get("marker"))
    except Exception:
        marker_ok = False
    media = media_root().resolve()
    separate = bool(root and root != media and root not in media.parents and media not in root.parents
                    and source not in {_workspace_mount(media)[1], _workspace_mount(Path("/"))[1]})
    if root and separate:
        paths, _, uncertain = _media_layout()
        separate = not uncertain and all(str(root) != b and source != _workspace_mount(Path(b))[1] for b in paths)
    ready = bool(root and root.is_dir() and os.access(root, os.W_OK) and not root.is_symlink() and mount == cfg.get("mount")
                 and source == cfg.get("source") and mount != "/" and marker_ok and separate)
    disks = workspace_disk_inventory(_disk_rows(), root, media) if include_candidates else []
    if include_candidates:
        env = read_env_file()
        paths, external, uncertain = _media_layout()
        layout = {"mediaBranches": paths, "externalPool": external, "layoutUnknown": uncertain,
                  "inboxPath": env.get("INBOX_ROOT","/mnt/media/inbox"),
                  "dbPath": env.get("MEDIAHUB_CACHE_DB","/var/lib/mediahub/cache.db")}
    else:
        layout = {}
    choices = sorted({v["mount"] for disk in disks for v in disk["workspaceMounts"]})
    return {**layout, "configured": bool(root), "ready": ready, "root": str(root) if root else "",
            "mount": mount if ready else cfg.get("mount", ""), "source": source if ready else "",
            "stats": _mount_stats(root) if ready else {"total":0,"free":0,"used":0,"percent":0},
            "mediaRoot": str(media_root()), "candidates": choices, "disks": disks,
            "message": "Том подключён" if ready else ("Том недоступен или изменился" if root else "Выберите отдельный смонтированный том")}


def configure_workspace_storage(raw: str) -> Dict:
    """Закрепить отдельный смонтированный том без форматирования и переноса медиатеки."""
    path = Path((raw or "").strip())
    if not path.is_absolute() or not str(path).startswith(("/mnt/", "/srv/")):
        raise ValueError("Выберите точку монтирования в /mnt или /srv")
    target = path.resolve()
    if target != path or not target.is_dir() or target.is_symlink():
        raise ValueError("Том должен существовать и не быть ссылкой")
    if not os.access(target, os.W_OK):
        raise ValueError("Нет права записи на выбранный том")
    media = media_root().resolve()
    if target == media or target in media.parents or media in target.parents:
        raise ValueError("Том файлов не должен находиться внутри медиатеки или содержать её")
    mount, source = _workspace_mount(target)
    _, media_source = _workspace_mount(media)
    system_source = _workspace_mount(Path("/"))[1]
    source_device = source.split("[", 1)[0]
    branch_sources = {_workspace_mount(Path(b["mountpoint"]))[1].split("[", 1)[0]
                      for b in ({"mountpoint": path} for path in _media_layout()[0])}
    if _media_layout()[2] or str(target) in _media_layout()[0]:
        raise ValueError("Нельзя использовать диск медиатеки или неподтверждённого пула")
    if mount != str(target) or mount == "/" or not source or source_device in {
        media_source.split("[", 1)[0], system_source.split("[", 1)[0]
    } or source_device in branch_sources:
        raise ValueError("Нужен отдельный подключённый том, отличный от медиатеки и системного диска")
    marker = target / ".mediahub-workspace"
    if marker.is_symlink():
        raise ValueError("Маркер хранилища не может быть ссылкой")
    old = _load_json(WORKSPACE_STORAGE_FILE, {})
    if not isinstance(old, dict):
        old = {}
    marker_value = old.get("marker") if old.get("root") == str(target) else None
    created = not marker.exists()
    if created:
        marker_value = secrets.token_hex(24)
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(marker_value)
    elif not marker_value or marker.read_text(encoding="utf-8") != marker_value:
        raise ValueError("На томе найден чужой маркер хранилища")
    try:
        _save_json(WORKSPACE_STORAGE_FILE, {"root":str(target), "mount":mount, "source":source, "marker":marker_value})
    except Exception:
        if created:
            marker.unlink(missing_ok=True)
        raise
    WORKSPACE_STORAGE_FILE.chmod(0o600)
    return workspace_storage_status()


def _set_media_root_env(target: Path) -> None:
    vals = read_env_file()
    vals.update({
        "MEDIA_ROOT": str(target),
        "MOVIES_ROOT": str(target / "movies"),
        "TV_ROOT": str(target / "tv"),
        "ANIME_ROOT": str(target / "anime"),
        "INBOX_ROOT": str(target / "inbox"),
        "MEDIAHUB_CACHE_DB": str(target / ".mediahub" / "mediahub.db"),
    })
    # Preserve comments and ordering as much as possible.
    lines = ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines() if ENV_FILE.exists() else []
    update = {k: vals[k] for k in ["MEDIA_ROOT", "MOVIES_ROOT", "TV_ROOT", "ANIME_ROOT", "INBOX_ROOT", "MEDIAHUB_CACHE_DB"]}
    found: Set[str] = set()
    out: List[str] = []
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            key = line.split("=", 1)[0].strip()
            if key in update:
                out.append(f"{key}={update[key]}")
                found.add(key)
                continue
        out.append(line)
    for key, value in update.items():
        if key not in found:
            out.append(f"{key}={value}")
    ENV_FILE.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
    try: ENV_FILE.chmod(0o600)
    except Exception: pass
    # Keep systemd ordered after the actual media mount even when the user
    # chooses a custom mountpoint instead of /mnt/media.
    unit=Path("/etc/systemd/system/mediahub.service")
    try:
        if unit.exists():
            text=unit.read_text(encoding="utf-8",errors="replace")
            line=f"RequiresMountsFor={target}"
            if re.search(r"(?m)^RequiresMountsFor=.*$",text):
                text=re.sub(r"(?m)^RequiresMountsFor=.*$",line,text)
            else:
                text=text.replace("[Unit]\n","[Unit]\n"+line+"\n",1)
            unit.write_text(text,encoding="utf-8")
            subprocess.run(["systemctl","daemon-reload"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    except Exception:
        pass


def migrate_database_to_media_root(target: Path) -> Path:
    """Move MediaHub's SQLite state into the persistent media storage.

    sqlite backup() gives us a transactionally consistent copy even if the old
    database is in WAL mode. The web service keeps using its old open path until
    the Setup Center-requested restart, then systemd reads the new env path.
    """
    target=Path(target)
    state_dir=target / ".mediahub"
    state_dir.mkdir(parents=True,exist_ok=True)
    try: state_dir.chmod(0o700)
    except Exception: pass
    dest=state_dir / "mediahub.db"
    vals=read_env_file()
    src=Path(vals.get("MEDIAHUB_CACHE_DB") or "/var/lib/mediahub/cache.db")
    legacy=Path("/var/lib/mediahub/cache.db")
    try:
        if src.resolve()==dest.resolve() and not dest.exists() and legacy.exists():
            src=legacy
        if src.resolve()!=dest.resolve() and src.exists() and not dest.exists():
            old=sqlite3.connect(str(src),timeout=10)
            new=sqlite3.connect(str(dest),timeout=10)
            try: old.backup(new)
            finally: new.close();old.close()
            log(f"База MediaHub перенесена: {src} -> {dest}")
        elif not dest.exists():
            sqlite3.connect(str(dest)).close()
    except Exception as e:
        raise RuntimeError(f"Не удалось перенести базу MediaHub в MediaPool: {e}")
    try: dest.chmod(0o600)
    except Exception: pass
    return dest


def _safe_pool_mountpoint(raw: str) -> Path:
    target = Path((raw or "/mnt/media").strip()).resolve()
    forbidden = {Path("/"), Path("/etc"), Path("/usr"), Path("/var"), Path("/opt"), Path("/boot"), Path("/proc"), Path("/sys"), Path("/dev")}
    if any(ch.isspace() for ch in str(target)):
        raise RuntimeError("Точка монтирования не должна содержать пробелы")
    if target in forbidden or str(target).startswith("/etc/") or str(target).startswith("/var/lib/mediahub"):
        raise RuntimeError(f"Небезопасная точка монтирования: {target}")
    return target


def _managed_fstab_text(branches: List[Dict], mountpoint: Path, pool_name: str, reserve_gb: int) -> str:
    lines = [FSTAB_BEGIN, "# Managed by MediaHub Storage Wizard. Do not edit this block by hand."]
    for b in branches:
        lines.append(f"UUID={b['uuid']} {b['mountpoint']} ext4 defaults,nofail,x-systemd.device-timeout=30 0 2")
    source = ":".join(str(b["mountpoint"]) for b in branches)
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", pool_name or "MediaHubPool")[:40] or "MediaHubPool"
    opts = f"defaults,allow_other,use_ino,category.create=pfrd,func.getattr=newest,minfreespace={max(1, int(reserve_gb))}G,moveonenospc=true,fsname={safe_name}"
    lines.append(f"{source} {mountpoint} mergerfs {opts} 0 0")
    lines.append(FSTAB_END)
    return "\n".join(lines) + "\n"


def _replace_fstab_block(block: str) -> None:
    old = FSTAB_FILE.read_text(encoding="utf-8", errors="replace") if FSTAB_FILE.exists() else ""
    pattern = re.compile(re.escape(FSTAB_BEGIN) + r".*?" + re.escape(FSTAB_END) + r"\n?", re.S)
    cleaned = pattern.sub("", old).rstrip() + "\n\n"
    backup = FSTAB_FILE.with_name("fstab.mediahub-backup")
    if FSTAB_FILE.exists() and not backup.exists():
        shutil.copy2(FSTAB_FILE, backup)
    FSTAB_FILE.write_text(cleaned + block, encoding="utf-8")


def _partition_for_disk(disk: str) -> str:
    for _ in range(15):
        p = subprocess.run(["lsblk", "-nrpo", "PATH,TYPE", disk], text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        for line in (p.stdout or "").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[-1] == "part":
                return parts[0]
        time.sleep(0.4)
    raise RuntimeError(f"Не удалось найти новый раздел на {disk}")


def _format_pool_disk(disk: str, index: int) -> Dict:
    base = Path(disk).name
    log(f"Подготавливаю {disk}: таблица GPT + ext4. Все прежние данные на этом диске удаляются.")
    run(["wipefs", "-a", disk])
    run(["parted", "-s", disk, "mklabel", "gpt"])
    run(["parted", "-s", "-a", "optimal", disk, "mkpart", "primary", "ext4", "1MiB", "100%"])
    run(["partprobe", disk], check=False)
    run(["udevadm", "settle"], check=False)
    part = _partition_for_disk(disk)
    label = re.sub(r"[^A-Za-z0-9_-]", "", f"MH{index}_{base}")[:16]
    run(["mkfs.ext4", "-F", "-L", label, part])
    run(["tune2fs", "-m", "0", part], check=False)
    run(["udevadm", "settle"], check=False)
    uuid_value = subprocess.check_output(["blkid", "-s", "UUID", "-o", "value", part], text=True, timeout=8).strip()
    if not uuid_value:
        raise RuntimeError(f"Не удалось получить UUID для {part}")
    mount_dir = BRANCH_ROOT / ("disk-" + re.sub(r"[^A-Za-z0-9]", "", uuid_value)[:8].lower())
    mount_dir.mkdir(parents=True, exist_ok=True)
    return {"device": disk, "partition": part, "uuid": uuid_value, "label": label, "mountpoint": str(mount_dir)}


def _stop_storage_consumers() -> List[str]:
    units = [
        "jellyfin.service", qbit_unit(), "radarr.service", "sonarr.service", "prowlarr.service",
        "mediahub-cache.timer", "mediahub-local-cache.timer", "mediahub-organizer.timer",
    ]
    active = [u for u in units if systemctl_active(u)]
    for unit in active:
        run(["systemctl", "stop", unit], check=False)
    return active


def _restart_units(units: List[str]) -> None:
    for unit in units:
        run(["systemctl", "start", unit], check=False)


def _mount_pool(branches: List[Dict], mountpoint: Path) -> None:
    BRANCH_ROOT.mkdir(parents=True, exist_ok=True)
    mountpoint.mkdir(parents=True, exist_ok=True)
    for b in branches:
        Path(b["mountpoint"]).mkdir(parents=True, exist_ok=True)
        if subprocess.run(["findmnt", "-rn", "-M", b["mountpoint"]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0:
            run(["mount", b["mountpoint"]])
    run(["mount", str(mountpoint)])


def _pool_target_is_safe_for_first_mount(target: Path) -> None:
    if subprocess.run(["findmnt", "-rn", "-M", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        raise RuntimeError(f"{target} уже является точкой монтирования. Выбери другой путь или используй существующее хранилище.")
    # Sub-mounts under the target would be hidden as well. Never cover them.
    try:
        nested = subprocess.run(["findmnt", "-rn", "-R", str(target)], text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5).stdout.strip()
        if nested:
            raise RuntimeError(f"Внутри {target} есть смонтированные файловые системы. MediaHub не будет их скрывать новым пулом.")
    except RuntimeError:
        raise
    except Exception:
        pass
    if target.exists():
        try:
            has_data = any(x.is_file() or x.is_symlink() for x in target.rglob("*"))
        except Exception:
            has_data = True
        if has_data:
            raise RuntimeError(f"{target} содержит данные. MediaHub не будет скрывать их новым пулом. Используй другой путь или режим существующей папки.")


def storage_pool_job() -> int:
    ensure_state_dir()
    with LOCK_FILE.open("w") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 2
        LOG_FILE.write_text("", encoding="utf-8")
        payload = _load_json(STORAGE_REQUEST_FILE, {})
        selected = [str(x) for x in payload.get("disks", []) if str(x).startswith("/dev/")]
        confirm = str(payload.get("confirm") or "")
        pool_name = str(payload.get("pool_name") or "MediaPool").strip()[:40] or "MediaPool"
        reserve_gb = max(1, min(10000, int(payload.get("reserve_gb") or 20)))
        cfg = load_storage_config()
        if any(_media_layout()[1:]):
            write_state(running=False, ok=False, progress=0, message="Внешний или неопределённый пул: управление дисками через Debian")
            return 1
        existing = bool(cfg.get("type") == "mergerfs" and cfg.get("branches"))
        target = _safe_pool_mountpoint(cfg.get("mountpoint") if existing else str(payload.get("mountpoint") or "/mnt/media"))
        if not selected:
            write_state(running=False, ok=False, progress=0, message="Не выбран ни один диск")
            return 1
        if confirm != "ERASE":
            write_state(running=False, ok=False, progress=0, message="Не подтверждено удаление данных")
            return 1
        # Re-read the hardware immediately before destructive operations.
        rows = {x["path"]: x for x in _disk_rows()}
        bad = [d for d in selected if d not in rows or not rows[d].get("eligible")]
        if bad:
            write_state(running=False, ok=False, progress=0, message="Диск больше не является безопасным для очистки: " + ", ".join(bad))
            return 1
        write_state(running=True, ok=None, component="storage-pool", progress=2, current="check", message="Проверяю диски и точку монтирования")
        log("MediaHub Storage Wizard")
        log("Выбрано: " + ", ".join(selected))
        stopped: List[str] = []
        try:
            if not existing:
                _pool_target_is_safe_for_first_mount(target)
            write_state(running=True, progress=8, current="packages", message="Устанавливаю инструменты хранилища")
            apt_install("parted", "e2fsprogs", "mergerfs", "util-linux")
            ensure_media_account()
            BRANCH_ROOT.mkdir(parents=True, exist_ok=True)
            fuse_conf = Path("/etc/fuse.conf")
            try:
                text = fuse_conf.read_text(encoding="utf-8", errors="replace") if fuse_conf.exists() else ""
                if not re.search(r"(?m)^\s*user_allow_other\s*$", text):
                    fuse_conf.write_text(text.rstrip() + "\nuser_allow_other\n", encoding="utf-8")
            except Exception:
                pass
            if existing:
                write_state(running=True, progress=14, current="stop", message="Приостанавливаю медиасервисы")
                stopped = _stop_storage_consumers()
                if subprocess.run(["findmnt", "-rn", "-M", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                    run(["umount", str(target)])
            branches = [dict(x) for x in cfg.get("branches", [])] if existing else []
            start_idx = len(branches) + 1
            total = len(selected)
            for offset, disk in enumerate(selected):
                pct = 20 + int((offset / max(1, total)) * 48)
                write_state(running=True, progress=pct, current=disk, message=f"Подготавливаю {disk}")
                branch = _format_pool_disk(disk, start_idx + offset)
                branches.append(branch)
                # Persist membership immediately. If the host loses power before the final mount,
                # the freshly formatted disk is still marked as a pool member and won't be offered for erasure again.
                _save_json(STORAGE_CONFIG_FILE, {
                    "type":"mergerfs", "name": cfg.get("name", pool_name) if existing else pool_name,
                    "mountpoint":str(target), "reserve_gb":int(cfg.get("reserve_gb") or reserve_gb) if existing else reserve_gb,
                    "branches":branches, "pending":True, "updated_at":now_iso(),
                })
            write_state(running=True, progress=72, current="fstab", message="Сохраняю постоянное монтирование")
            block = _managed_fstab_text(branches, target, pool_name if not existing else cfg.get("name", pool_name), reserve_gb if not existing else int(cfg.get("reserve_gb") or reserve_gb))
            _replace_fstab_block(block)
            run(["systemctl", "daemon-reload"], check=False)
            write_state(running=True, progress=80, current="mount", message="Монтирую MediaPool")
            _mount_pool(branches, target)
            _set_media_root_env(target)
            # install_storage now uses the new env value and prepares the folders inside the pool.
            install_storage()
            final_cfg = {
                "type": "mergerfs", "name": cfg.get("name", pool_name) if existing else pool_name,
                "mountpoint": str(target), "reserve_gb": int(cfg.get("reserve_gb") or reserve_gb) if existing else reserve_gb,
                "branches": branches, "pending": False, "updated_at": now_iso(),
            }
            _save_json(STORAGE_CONFIG_FILE, final_cfg)
            write_state(running=True, progress=94, current="verify", message="Проверяю пул")
            if subprocess.run(["findmnt", "-rn", "-M", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0:
                raise RuntimeError("MediaPool записан в fstab, но не смонтирован")
            if stopped:
                _restart_units(stopped)
                stopped = []
            write_state(running=False, ok=True, component="storage-pool", current="", progress=100, finished_at=now_iso(), message=("Диски добавлены в MediaPool" if existing else "MediaPool создан"), restartRequired=True)
            log("✓ MediaPool готов. Перезапусти MediaHub, чтобы приложение перечитало новый MEDIA_ROOT.")
            return 0
        except Exception as e:
            log(f"✗ Ошибка хранилища: {e}")
            if stopped:
                _restart_units(stopped)
            write_state(running=False, ok=False, component="storage-pool", finished_at=now_iso(), message=str(e))
            return 1


def workspace_prepare_job() -> int:
    """После повторной проверки очистить выбранный диск и подключить его как личный том."""
    ensure_state_dir()
    with LOCK_FILE.open("w") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            WORKSPACE_PREPARE_FILE.unlink(missing_ok=True)
            return 2
        LOG_FILE.write_text("", encoding="utf-8")
        payload = _load_json(WORKSPACE_PREPARE_FILE, {})
        WORKSPACE_PREPARE_FILE.unlink(missing_ok=True)
        disk = payload.get("disk", "")
        target = Path("/mnt/workspace")
        write_state(running=True, ok=None, component="workspace-prepare", progress=2,
                    current="check", message="Повторно проверяю выбранный диск")
        try:
            if payload.get("confirm") != "ERASE" or not disk.startswith("/dev/"):
                raise RuntimeError("Нет подтверждённого запроса на подготовку диска")
            if WORKSPACE_STORAGE_FILE.exists():
                raise RuntimeError("Файловый том уже закреплён")
            row = next((x for x in _disk_rows() if x["path"] == disk), None)
            fingerprint = {"size": row["size"], "serial": row.get("serial") or "",
                           "partitions": [[p["path"], p.get("uuid") or "", p.get("fstype") or "", p["size"]]
                                          for p in row.get("partitions", [])]} if row else None
            if not row or not row.get("eligible") or fingerprint != payload.get("fingerprint"):
                raise RuntimeError("Диск изменился, занят или больше не доступен для очистки")
            if target.is_symlink() or (_workspace_mount(target)[0] == str(target)):
                raise RuntimeError("Точка /mnt/workspace уже занята")
            if target.exists() and (not target.is_dir() or any(target.iterdir())):
                raise RuntimeError("В /mnt/workspace уже есть данные. Выберите другой пустой путь вручную")
            if not os.access(FSTAB_FILE, os.W_OK):
                raise RuntimeError("Нет права сохранить постоянное подключение диска")
            fstab_lines = FSTAB_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
            if any(len(fields) >= 2 and fields[1] == str(target) for line in fstab_lines
                   if line.strip() and not line.lstrip().startswith("#") for fields in [line.split()]):
                raise RuntimeError("В /etc/fstab уже есть подключение для /mnt/workspace; очистка не начата")
            write_state(running=True, progress=12, current="tools", message="Проверяю инструменты подготовки")
            for command in ("wipefs", "parted", "partprobe", "mkfs.ext4", "blkid", "mount", "umount", "udevadm", "tune2fs"):
                if not shutil.which(command):
                    raise RuntimeError(f"Не найдена утилита {command}; очистка не начата")
            with tempfile.TemporaryDirectory(prefix=".workspace-mount-check-", dir="/mnt") as probe:
                if run(["mount", "-t", "tmpfs", "-o", "size=1m", "tmpfs", probe], check=False).returncode != 0:
                    raise RuntimeError("Система не разрешает монтирование дисков; очистка не начата")
                run(["umount", probe])
            write_state(running=True, progress=25, current=disk, message=f"Очищаю {disk} и создаю ext4")
            run(["wipefs", "-a", disk])
            run(["parted", "-s", disk, "mklabel", "gpt"])
            run(["parted", "-s", "-a", "optimal", disk, "mkpart", "primary", "ext4", "1MiB", "100%"])
            run(["partprobe", disk], check=False)
            run(["udevadm", "settle"], check=False)
            part = _partition_for_disk(disk)
            write_state(running=True, progress=52, current=part, message="Форматирую файловый том")
            run(["mkfs.ext4", "-F", "-L", "MHWorkspace", part])
            run(["tune2fs", "-m", "0", part], check=False)
            run(["udevadm", "settle"], check=False)
            uuid_value = subprocess.check_output(["blkid", "-s", "UUID", "-o", "value", part], text=True, timeout=8).strip()
            if not re.fullmatch(r"[A-Fa-f0-9-]{8,64}", uuid_value):
                raise RuntimeError("Не удалось подтвердить UUID нового тома")
            target.mkdir(parents=True, exist_ok=True, mode=0o700)
            write_state(running=True, progress=75, current="mount", message="Подключаю том для личных файлов")
            run(["mount", "-t", "ext4", part, str(target)])
            target.chmod(0o700)
            configure_workspace_storage(str(target))
            old = FSTAB_FILE.read_text(encoding="utf-8", errors="replace")
            pattern = re.compile(re.escape(WORKSPACE_FSTAB_BEGIN) + r".*?" + re.escape(WORKSPACE_FSTAB_END) + r"\n?", re.S)
            block = (f"{WORKSPACE_FSTAB_BEGIN}\n# Managed by MediaHub Workspace.\n"
                     f"UUID={uuid_value} {target} ext4 defaults,nofail,x-systemd.device-timeout=30 0 2\n"
                     f"{WORKSPACE_FSTAB_END}\n")
            backup = FSTAB_FILE.with_name("fstab.mediahub-workspace-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".bak")
            shutil.copy2(FSTAB_FILE, backup)
            temp = FSTAB_FILE.with_name("fstab.mediahub-workspace-tmp")
            temp.write_text(pattern.sub("", old).rstrip() + "\n\n" + block, encoding="utf-8")
            temp.replace(FSTAB_FILE)
            run(["systemctl", "daemon-reload"], check=False)
            write_state(running=False, ok=True, component="workspace-prepare", current="", progress=100,
                        finished_at=now_iso(), message="Файловый том подготовлен и подключён")
            return 0
        except Exception as error:
            log(f"✗ Не удалось подготовить файловый том: {error}")
            write_state(running=False, ok=False, component="workspace-prepare", finished_at=now_iso(), message=str(error))
            return 1


def systemctl_active(unit: str) -> bool:
    return subprocess.run(["systemctl", "is-active", "--quiet", unit], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def systemctl_enabled(unit: str) -> bool:
    return subprocess.run(["systemctl", "is-enabled", "--quiet", unit], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def unit_exists(unit: str) -> bool:
    paths = [Path("/etc/systemd/system") / unit, Path("/lib/systemd/system") / unit, Path("/usr/lib/systemd/system") / unit]
    if any(p.exists() for p in paths):
        return True
    p = subprocess.run(["systemctl", "list-unit-files", unit, "--no-legend"], text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return bool(p.stdout.strip())


COMMAND_VERSIONS: Dict[tuple, str] = {}


QBIT_UNITS = ("qbittorrent-nox.service", "qbittorrent.service")
QBIT_UNIT_CACHE: Dict[str, object] = {}


def qbit_unit() -> str:
    """Служба qBittorrent на этом сервере: созданная MediaHUB, ручная qbittorrent.service или qbittorrent-nox@пользователь."""
    if QBIT_UNIT_CACHE.get("expires", 0) > time.time():
        return str(QBIT_UNIT_CACHE["unit"])
    unit = _detect_qbit_unit()
    QBIT_UNIT_CACHE.update(unit=unit, expires=time.time() + 30)
    return unit


def _detect_qbit_unit() -> str:
    """Найти службу qBittorrent без кэша."""
    candidates = list(QBIT_UNITS)
    try:
        p = subprocess.run(["systemctl", "list-units", "--all", "--plain", "--no-legend", "qbittorrent-nox@*.service"], text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
        candidates += [line.split()[0] for line in p.stdout.splitlines() if line.split()]
    except Exception:
        pass
    # Работающая служба важнее созданной по умолчанию: иначе портал не видит
    # qBittorrent, установленный вручную, и мастер ставит второй экземпляр на тот же порт.
    for unit in candidates:
        if systemctl_active(unit):
            return unit
    for unit in candidates:
        if unit_exists(unit):
            return unit
    return QBIT_UNITS[0]


def command_version(command: List[str]) -> str:
    """Версия программы; Radarr/Sonarr/Prowlarr стартуют секундами, поэтому ответ хранится до замены файла."""
    try:
        key = (tuple(command), os.stat(shutil.which(command[0]) or command[0]).st_mtime_ns)
    except OSError:
        key = None
    if key in COMMAND_VERSIONS:
        return COMMAND_VERSIONS[key]
    version = ""
    try:
        p = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=5)
        text = (p.stdout or "").strip().splitlines()
        if text:
            m = re.search(r"\d+(?:\.\d+){1,4}(?:[-+][\w.]+)?", " ".join(text[:3]))
            version = m.group(0) if m else text[0][:80]
    except Exception:
        pass
    if key and version:
        COMMAND_VERSIONS[key] = version
    return version


def warm_versions() -> None:
    """Параллельно узнать версии сервисов при старте портала, чтобы первое открытие настроек не ждало."""
    from concurrent.futures import ThreadPoolExecutor
    commands = [[str(Path("/opt") / name / name), "--version"] for name in ("Radarr", "Sonarr", "Prowlarr")]
    commands = [c for c in commands if Path(c[0]).exists()]
    if shutil.which("qbittorrent-nox"):
        commands.append(["qbittorrent-nox", "--version"])
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(command_version, commands))


def dpkg_version(package: str) -> str:
    try:
        p = subprocess.run(["dpkg-query", "-W", "-f=${Version}", package], text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
        return p.stdout.strip() if p.returncode == 0 else ""
    except Exception:
        return ""

def qbit_temporary_password(unit: str = QBIT_UNITS[0]) -> str:
    try:
        p=subprocess.run(["journalctl","-u",unit,"-b","-n","100","--no-pager"],text=True,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=5)
        text=p.stdout or ""
        matches=re.findall(r"temporary password[^:\n]*:\s*([^\s]+)",text,re.I)
        return matches[-1].strip() if matches else ""
    except Exception:
        return ""


def host_info() -> Dict:
    data = {}
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                data[k] = v.strip().strip('"')
    except Exception:
        pass
    arch = platform.machine().lower()
    virt = ""
    containerized = False
    try:
        p = subprocess.run(["systemd-detect-virt"], text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3)
        virt = (p.stdout or "").strip() if p.returncode == 0 else ""
        containerized = subprocess.run(["systemd-detect-virt", "--container", "--quiet"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3).returncode == 0
    except Exception:
        pass
    return {
        "name": data.get("PRETTY_NAME") or data.get("NAME") or platform.system(),
        "id": data.get("ID", ""),
        "codename": data.get("VERSION_CODENAME", ""),
        "arch": arch,
        "virtualization": virt,
        "container": containerized,
        "supported": (data.get("ID") in {"debian", "ubuntu"} or "debian" in data.get("ID_LIKE", "") or "ubuntu" in data.get("ID_LIKE", "")) and arch in {"x86_64", "amd64", "aarch64", "arm64", "armv7l", "armhf"},
    }


def component_status() -> List[Dict]:
    root = media_root()
    host_ip = ""
    try:
        host_ip = subprocess.check_output(["hostname", "-I"], text=True, timeout=3).split()[0]
    except Exception:
        host_ip = "127.0.0.1"

    statuses = []
    for key in RECOMMENDED:
        meta = COMPONENT_META[key]
        installed = False
        running = False
        enabled = False
        version = ""
        detail = ""
        temporary_password = ""
        if key == "storage":
            required = [root / "movies", root / "tv", root / "anime", root / "inbox"]
            installed = all(p.exists() for p in required)
            running = installed
            enabled = installed
            detail = str(root)
        elif key == "qbittorrent":
            unit = qbit_unit()
            installed = shutil.which("qbittorrent-nox") is not None or unit_exists(unit)
            running = systemctl_active(unit)
            enabled = systemctl_enabled(unit)
            version = command_version(["qbittorrent-nox", "--version"]) if shutil.which("qbittorrent-nox") else ""
            temporary_password = qbit_temporary_password(unit) if running else ""
            detail = unit
        elif key == "jellyfin":
            installed = bool(dpkg_version("jellyfin")) or shutil.which("jellyfin") is not None
            running = systemctl_active("jellyfin.service")
            enabled = systemctl_enabled("jellyfin.service")
            version = dpkg_version("jellyfin")
        elif key in {"radarr", "sonarr", "prowlarr"}:
            proper = key.capitalize()
            binary = Path("/opt") / proper / proper
            installed = binary.exists()
            running = systemctl_active(f"{key}.service")
            enabled = systemctl_enabled(f"{key}.service")
            version = command_version([str(binary), "--version"]) if installed else ""
        elif key == "automation":
            units = ["mediahub-cache.timer", "mediahub-local-cache.timer", "mediahub-organizer.timer"]
            installed = all(unit_exists(u) for u in units)
            running = all(systemctl_active(u) for u in units)
            enabled = all(systemctl_enabled(u) for u in units)
            missing=[u for u in units if not unit_exists(u)]
            detail = ("Отсутствуют: "+", ".join(missing) if missing else
                      "Автоперенос: "+("работает" if systemctl_active(units[-1]) else "выключен"))
        port = meta.get("port")
        statuses.append({
            "key": key,
            "title": meta["title"],
            "description": meta["description"],
            "installed": installed,
            "running": running,
            "enabled": enabled,
            "version": version,
            "port": port,
            "url": f"http://{host_ip}:{port}" if port else "",
            "detail": detail,
            "temporaryPassword": temporary_password,
        })
    return statuses


def apt_install(*packages: str) -> None:
    run(["apt-get", "update", "-qq"])
    env = os.environ.copy()
    env["DEBIAN_FRONTEND"] = "noninteractive"
    cmd = ["apt-get", "install", "-y", "-qq", *packages]
    log("Устанавливаю системные зависимости…")
    p = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    if p.stdout:
        for line in p.stdout.rstrip().splitlines():
            log(line)
    if p.returncode:
        raise RuntimeError(f"apt завершился с кодом {p.returncode}")


def ensure_media_account() -> None:
    if subprocess.run(["getent", "group", "media"], stdout=subprocess.DEVNULL).returncode != 0:
        run(["groupadd", "--system", "media"])
    if subprocess.run(["id", "media"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0:
        run(["useradd", "--system", "--gid", "media", "--home-dir", "/var/lib/media", "--create-home", "--shell", "/usr/sbin/nologin", "media"])


def check_media_mount(root):
    """Не создавать каталог вместо отключённого диска или mergerfs."""
    if not root.is_absolute() or root == Path("/") or ".." in root.parts:
        raise RuntimeError("Небезопасный путь хранилища")
    if root.parts[1] in ("mnt","media") and (root.resolve()!=root or
            not root.is_dir() or root.stat().st_dev==os.stat("/").st_dev):
        raise RuntimeError(f"Медиадиск {root} не подключён. Запись на системный диск запрещена.")


def inbox_paths(inbox):
    """Проверить все пути до записи, не переходить по символьным ссылкам."""
    check_media_mount(inbox)
    paths={k:inbox/k for k in ("movies","tv","anime","manual")}
    for d in paths.values():
        if d.resolve()!=d or (d.exists() and not d.is_dir()):
            raise RuntimeError(f"Проверьте папку загрузок: {d}")
        if d.exists() and d.stat().st_dev!=inbox.stat().st_dev:
            raise RuntimeError(f"Папка загрузок находится на другом томе: {d}")
    return paths


def managed_qbit():
    """Править только собственный локальный профиль, не сторонний клиент."""
    unit=Path("/etc/systemd/system/qbittorrent-nox.service")
    return (unit.is_file() and not unit.is_symlink() and
            "Description=qBittorrent headless service for MediaHub" in unit.read_text()
            and "--profile=/var/lib/qbittorrent" in unit.read_text()
            and read_env_file().get("QBIT_URL","http://127.0.0.1:8080").rstrip("/") in
            {"http://127.0.0.1:8080","http://localhost:8080"})


def sync_download_paths(api, paths):
    """Сохранить пользовательские настройки; не перемещать старые задачи через AutoTMM."""
    prefs=api("app/preferences")
    cats=api("torrents/categories")
    tasks=api("torrents/info")
    if not isinstance(tasks,list):raise RuntimeError("Не удалось проверить очередь qBittorrent")
    default=str(paths["manual"])
    old=prefs.get("save_path","").rstrip("/")
    legacy=old in ("","/var/lib/qbittorrent/qBittorrent/downloads","/var/lib/qbittorrent/Downloads")
    if tasks:
        if legacy:log("Очередь не пуста: настройка старого пути отложена до её освобождения.")
        return
    for cat,d in paths.items():
        current=cats.get(cat,{}).get("savePath","").rstrip("/")
        if current==str(d):continue
        if current and not current.startswith("/var/lib/qbittorrent/"):continue
        api("torrents/"+("editCategory" if cat in cats else "createCategory"),category=cat,savePath=str(d))
    if legacy or old==default:
        desired={"save_path":default,"auto_tmm_enabled":True}
        if prefs.get("temp_path_enabled") and prefs.get("temp_path","").startswith("/var/lib/qbittorrent/"):
            desired["temp_path_enabled"]=False
        if any(prefs.get(k)!=v for k,v in desired.items()):
            api("app/setPreferences",json=json.dumps(desired))
        verified=api("app/preferences")
        if verified.get("save_path","").rstrip("/")!=default or not verified.get("auto_tmm_enabled") or (
                "temp_path_enabled" in desired and verified.get("temp_path_enabled")):
            raise RuntimeError("qBittorrent не подтвердил папку загрузок")
    after=api("torrents/categories")
    for cat,d in paths.items():
        if not cats.get(cat,{}).get("savePath") or cats[cat]["savePath"].startswith("/var/lib/qbittorrent/"):
            if after.get(cat,{}).get("savePath","").rstrip("/")!=str(d):
                raise RuntimeError(f"qBittorrent не подтвердил путь категории {cat}")


def configure_local_downloads():
    """Настройка через loopback без прокси, без изменения пароля или авторизации."""
    if not managed_qbit():return
    env=read_env_file()
    paths=inbox_paths(Path(env.get("INBOX_ROOT",str(media_root()/"inbox"))))
    for d in paths.values():
        if not d.is_dir() or run(["runuser","-u","media","--","test","-w",str(d)],check=False).returncode:
            raise RuntimeError(f"Нет доступа на запись: {d}")
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor())
    def api(route,**fields):
        data=urllib.parse.urlencode(fields).encode() if fields else None
        with opener.open("http://127.0.0.1:8080/api/v2/"+route,data,timeout=4) as r:
            return r.read() if fields else json.load(r)
    for n in range(10):
        try:
            api("app/preferences")
            break
        except urllib.error.HTTPError as e:
            if e.code!=403 or not env.get("QBIT_USER") or not env.get("QBIT_PASS"):raise
            if api("auth/login",username=env["QBIT_USER"],password=env["QBIT_PASS"]).strip()!=b"Ok.":
                raise RuntimeError("Проверьте вход qBittorrent")
            break
        except urllib.error.URLError:
            if n==9:raise
            time.sleep(1)
    sync_download_paths(api,paths)


def install_storage() -> None:
    ensure_media_account()
    root = media_root()
    check_media_mount(root)
    if not root.is_absolute() or str(root.resolve()) in {"/", "/etc", "/usr", "/var", "/opt"}:
        raise RuntimeError(f"Небезопасный MEDIA_ROOT: {root}")
    for p in [root / "movies", root / "tv", root / "anime", root / "inbox" / "movies", root / "inbox" / "tv", root / "inbox" / "anime", root / "inbox" / "manual"]:
        p.mkdir(parents=True, exist_ok=True)
        try:
            shutil.chown(p, user="media", group="media")
            p.chmod(0o2775)
        except Exception:
            pass
    # Keep the MediaHub catalog/history/cache with the media storage so an OS
    # reinstall does not throw away the local brain of the library.
    migrate_database_to_media_root(root)
    _set_media_root_env(root)
    log(f"Структура медиатеки готова: {root}; база: {root / '.mediahub' / 'mediahub.db'}")


def ensure_qbit_local_auth(text):
    """Сохранить заданную администратором авторизацию, добавить только отсутствующий параметр."""
    key=r"WebUI\LocalHostAuth"
    if re.search(r"(?mi)^\s*"+re.escape(key)+r"\s*=",text):return text
    section=re.search(r"(?mi)^\[Preferences\][ \t]*$",text)
    line=key+"=false"
    if section:return text[:section.end()]+"\n"+line+text[section.end():]
    return text.rstrip()+"\n[Preferences]\n"+line+"\n"


def install_qbittorrent() -> None:
    # Настройка клиента не должна повторно мигрировать уже подключённую БД.
    root=media_root()
    check_media_mount(root)
    inbox=Path(read_env_file().get("INBOX_ROOT",str(root/"inbox")))
    if not all((inbox/k).is_dir() for k in ("tv","movies","anime","manual")):
        install_storage()
    apt_install("qbittorrent-nox")
    ensure_media_account()
    existing = qbit_unit()
    if existing != QBIT_UNITS[0] and unit_exists(existing):
        # Уже настроенный qBittorrent не дублируем: второй экземпляр не займёт порт 8080
        # и потеряет торренты. Только даём его пользователю доступ к медиатеке и запускаем.
        user = subprocess.run(["systemctl", "show", "-p", "User", "--value", existing], text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5).stdout.strip()
        if user and user != "root":
            run(["usermod", "-a", "-G", "media", user], check=False)
        run(["systemctl", "enable", "--now", existing])
        log(f"qBittorrent уже установлен как {existing} — использую эту службу.")
        return
    data = Path("/var/lib/qbittorrent")
    data.mkdir(parents=True, exist_ok=True)
    shutil.chown(data, user="media", group="media")
    config_dir=data / "qBittorrent" / "config"
    config_dir.mkdir(parents=True,exist_ok=True)
    config=config_dir / "qBittorrent.conf"
    if not config.exists():
        config.write_text("""[Preferences]\nWebUI\\Enabled=true\nWebUI\\Address=*\nWebUI\\Port=8080\nWebUI\\LocalHostAuth=false\nWebUI\\UseUPnP=false\n""")
    else:
        text=config.read_text(encoding="utf-8",errors="replace")
        text=ensure_qbit_local_auth(text)
        config.write_text(text,encoding="utf-8")
    for pp in [data, data / "qBittorrent", config_dir, config]:
        try: shutil.chown(pp,user="media",group="media")
        except Exception: pass
    unit = """[Unit]\nDescription=qBittorrent headless service for MediaHub\nAfter=network-online.target\nWants=network-online.target\n\n[Service]\nType=simple\nUser=media\nGroup=media\nUMask=0002\nEnvironment=HOME=/var/lib/qbittorrent\nExecStart=/usr/bin/qbittorrent-nox --confirm-legal-notice --webui-port=8080 --profile=/var/lib/qbittorrent\nRestart=on-failure\nRestartSec=3\n\n[Install]\nWantedBy=multi-user.target\n"""
    Path("/etc/systemd/system/qbittorrent-nox.service").write_text(unit)
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "enable", "--now", "qbittorrent-nox.service"])
    QBIT_UNIT_CACHE.clear()
    install_automation(missing_only=True)
    configure_local_downloads()
    log("qBittorrent запущен на порту 8080. При первом входе используй временный пароль из журнала qBittorrent и затем задай постоянный пароль.")


def servarr_arch() -> str:
    a = platform.machine().lower()
    if a in {"x86_64", "amd64"}:
        return "x64"
    if a in {"aarch64", "arm64"}:
        return "arm64"
    if a in {"armv7l", "armhf", "arm"}:
        return "arm"
    raise RuntimeError(f"Архитектура {a} пока не поддерживается автоматической установкой Servarr")


def _servarr_url(app: str, arch: str) -> str:
    if app == "sonarr":
        return f"https://services.sonarr.tv/v1/download/main/latest?version=4&os=linux&arch={arch}"
    return f"https://{app}.servarr.com/v1/update/master/updatefile?os=linux&runtime=netcore&arch={arch}"


def _download_prowlarr(arch: str, archive: Path) -> None:
    """Скачать подходящий стабильный выпуск из официального GitHub и проверить SHA-256."""
    request = urllib.request.Request("https://api.github.com/repos/Prowlarr/Prowlarr/releases/latest",
                                     headers={"User-Agent": "MediaHUB"})
    with urllib.request.urlopen(request, timeout=20) as response:
        release = json.load(response)
    tag = release["tag_name"]
    if not re.fullmatch(r"v?[0-9]+(?:[.][0-9]+)+", tag):
        raise RuntimeError("Неизвестный формат версии Prowlarr")
    name = f"Prowlarr.master.{tag.lstrip('v')}.linux-core-{arch}.tar.gz"
    digest = next((a.get("digest") for a in release["assets"] if a["name"] == name), None)
    if not digest or not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
        raise RuntimeError(f"Нет проверяемого архива Prowlarr для {arch}")
    url = f"https://github.com/Prowlarr/Prowlarr/releases/download/{tag}/{name}"
    run(["curl", "-fL", "--proto", "=https", "--retry", "2", "--max-time", "300", "-o", str(archive), url])
    with archive.open("rb") as stream:
        checksum = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    if "sha256:" + checksum.hexdigest() != digest:
        raise RuntimeError("Контрольная сумма Prowlarr не совпадает. Установка отменена.")


def install_servarr(app: str) -> None:
    if app not in {"radarr", "sonarr", "prowlarr"}:
        raise RuntimeError("Unknown Servarr application")
    install_storage()
    apt_install("curl", "ca-certificates", "tar", "libicu-dev", "libssl-dev", "libsqlite3-0")
    ensure_media_account()
    proper = app.capitalize()
    arch = servarr_arch()
    url = _servarr_url(app, arch)
    dest = Path("/opt") / proper
    data = Path("/var/lib") / app
    with tempfile.TemporaryDirectory(prefix=f"mediahub-{app}-") as td:
        archive = Path(td) / f"{app}.tar.gz"
        extract = Path(td) / "extract"
        extract.mkdir()
        result = run(["curl", "-fL", "--proto", "=https", "--retry", "3", "--retry-delay", "2",
                      "--max-time", "300", "-o", str(archive), url], check=False)
        if result.returncode:
            if app != "prowlarr":
                raise RuntimeError(f"Не удалось скачать {proper}: curl {result.returncode}")
            log(f"Servarr недоступен (curl {result.returncode}). Проверяю выпуск Prowlarr на GitHub.")
            _download_prowlarr(arch, archive)
        run(["tar", "-xzf", str(archive), "-C", str(extract)])
        candidates = [p for p in extract.iterdir() if p.is_dir() and (p / proper).exists()]
        source = candidates[0] if candidates else extract
        if not (source / proper).is_file():
            raise RuntimeError(f"В архиве отсутствует {proper}")
        if unit_exists(f"{app}.service"):
            run(["systemctl", "stop", f"{app}.service"], check=False)
        if dest.exists():
            backup = Path(f"/opt/{proper}.mediahub-backup")
            if backup.exists():
                shutil.rmtree(backup, ignore_errors=True)
            dest.rename(backup)
        shutil.copytree(source, dest, dirs_exist_ok=True)
    data.mkdir(parents=True, exist_ok=True)
    (data / "tmp").mkdir(parents=True, exist_ok=True)
    for p in [dest, data]:
        for root, dirs, files in os.walk(p):
            try:
                shutil.chown(root, user="media", group="media")
            except Exception:
                pass
            for name in dirs:
                try: shutil.chown(Path(root) / name, user="media", group="media")
                except Exception: pass
            for name in files:
                try: shutil.chown(Path(root) / name, user="media", group="media")
                except Exception: pass
    binary = dest / proper
    binary.chmod(binary.stat().st_mode | 0o111)
    unit = f"""[Unit]\nDescription={proper} daemon for MediaHub\nAfter=network-online.target\nWants=network-online.target\n\n[Service]\nType=simple\nUser=media\nGroup=media\nUMask=0002\nEnvironment=TMPDIR={data}/tmp\nExecStart={binary} -nobrowser -data={data}\nRestart=on-failure\nRestartSec=5\nTimeoutStopSec=20\nLimitNOFILE=65536\n\n[Install]\nWantedBy=multi-user.target\n"""
    Path(f"/etc/systemd/system/{app}.service").write_text(unit)
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "enable", f"{app}.service"])
    run(["systemctl", "restart", f"{app}.service"])
    log(f"{proper} установлен и запущен.")


def install_automation(missing_only=False) -> None:
    appdir = Path("/opt/mediahub")
    if not (appdir / "cache_refresh.py").exists():
        raise RuntimeError("Не найдены файлы MediaHub в /opt/mediahub")
    units = {
        "mediahub-cache.service": f"""[Unit]\nDescription=Refresh MediaHub provider/catalog cache\nAfter=network-online.target\nWants=network-online.target\n\n[Service]\nType=oneshot\nWorkingDirectory={appdir}\nEnvironmentFile=/etc/mediahub.env\nExecStart={appdir}/venv/bin/python {appdir}/cache_refresh.py --full\n""",
        "mediahub-cache.timer": """[Unit]\nDescription=Refresh MediaHub discovery cache daily\n\n[Timer]\nOnBootSec=3min\nOnCalendar=*-*-* 04:00:00\nRandomizedDelaySec=20min\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n""",
        "mediahub-local-cache.service": f"""[Unit]\nDescription=Refresh MediaHub local library cache\nAfter=network-online.target\nWants=network-online.target\n\n[Service]\nType=oneshot\nWorkingDirectory={appdir}\nEnvironmentFile=/etc/mediahub.env\nExecStart={appdir}/venv/bin/python {appdir}/cache_refresh.py --local\n""",
        "mediahub-local-cache.timer": """[Unit]\nDescription=Refresh MediaHub local library every 10 minutes\n\n[Timer]\nOnBootSec=1min\nOnUnitActiveSec=10min\nAccuracySec=30s\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n""",
        "mediahub-organizer.service": f"""[Unit]\nDescription=MediaHub completed download organizer\nAfter=network-online.target mediahub.service\nWants=network-online.target\n\n[Service]\nType=oneshot\nWorkingDirectory={appdir}\nEnvironmentFile=/etc/mediahub.env\nExecStart={appdir}/venv/bin/python {appdir}/download_organizer.py\n""",
        "mediahub-organizer.timer": """[Unit]\nDescription=Organize completed MediaHub downloads\n\n[Timer]\nOnBootSec=2min\nOnUnitActiveSec=1min\nAccuracySec=15s\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n""",
    }
    missing=set()
    for name, body in units.items():
        if missing_only and (not name.startswith("mediahub-organizer.") or unit_exists(name)):continue
        target=Path("/etc/systemd/system", name)
        if target.is_symlink():raise RuntimeError(f"Служба защищена ссылкой: {name}")
        target.write_text(body)
        missing.add(name)
    if not missing:return
    run(["systemctl", "daemon-reload"])
    for timer in ["mediahub-cache.timer", "mediahub-local-cache.timer", "mediahub-organizer.timer"]:
        if missing_only and timer not in missing:continue
        run(["systemctl", "enable", "--now", timer])
        if timer=="mediahub-organizer.timer" and not systemctl_active(timer):
            raise RuntimeError("Таймер переноса не запущен")
    if missing_only:return
    run(["systemctl", "start", "mediahub-local-cache.service"], check=False)
    log("Автоматизация MediaHub включена.")


def repair_download_installation():
    """Запуск новой версии, в том числе из старого update.sh. Не включать отключённые вручную таймеры."""
    if not hasattr(os,"geteuid") or os.geteuid()!=0 or not managed_qbit():return
    ensure_state_dir()
    with LOCK_FILE.open("a") as lock:
        for attempt in range(90):
            try:
                fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
                break
            except BlockingIOError:
                time.sleep(1)
        else:raise RuntimeError("Установка ещё выполняется: повторите настройку автоматизации")
        check_media_mount(media_root())
        if not systemctl_active("qbittorrent-nox.service"):return
        install_automation(missing_only=True)
        configure_local_downloads()


def install_component(component: str) -> None:
    if component == "storage":
        install_storage()
    elif component == "qbittorrent":
        install_qbittorrent()
    elif component in {"radarr", "sonarr", "prowlarr"}:
        install_servarr(component)
    elif component == "automation":
        install_automation()
        configure_local_downloads()
    else:
        raise RuntimeError(f"Неизвестный компонент: {component}")


def install_job(component: str) -> int:
    ensure_state_dir()
    with LOCK_FILE.open("w") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("Другой установщик уже работает.")
            return 2
        LOG_FILE.write_text("", encoding="utf-8")
        steps = ["storage", "qbittorrent", "automation", "prowlarr", "radarr", "sonarr"] if component == "recommended" else [component]
        if any(x not in RECOMMENDED for x in steps):
            write_state(running=False, ok=False, message="Неизвестный компонент", component=component)
            return 1
        write_state(running=True, ok=None, component=component, progress=0, started_at=now_iso(), finished_at=None, message="Начинаю установку")
        log(f"MediaHub Setup: {component}")
        try:
            for i, item in enumerate(steps, 1):
                pct = int((i - 1) / len(steps) * 100)
                write_state(running=True, component=component, current=item, progress=pct, message=f"Устанавливаю {COMPONENT_META[item]['title']}")
                log("")
                log(f"=== {COMPONENT_META[item]['title']} ({i}/{len(steps)}) ===")
                status = {x["key"]: x for x in component_status()}.get(item, {})
                if status.get("installed") and item != "storage":
                    log("Компонент уже установлен. Выполняю проверку/восстановление конфигурации.")
                install_component(item)
                write_state(running=True, component=component, current=item, progress=int(i / len(steps) * 100), message=f"Готово: {COMPONENT_META[item]['title']}")
            if component == "recommended":
                connect_services()
            write_state(running=False, ok=True, component=component, current="", progress=100, finished_at=now_iso(), message="Установка завершена")
            log("")
            log("✓ Установка завершена.")
            if component == "recommended":
                run(["systemd-run","--unit=mediahub-setup-restart","--collect","--on-active=3s","/usr/bin/systemctl","restart","mediahub.service"],check=False)
            return 0
        except Exception as e:
            log("")
            log(f"✗ Ошибка: {e}")
            write_state(running=False, ok=False, component=component, finished_at=now_iso(), message=str(e))
            return 1


def https_domain(value):
    """Проверить домен для nginx и Certbot; адреса с портами и путями не принимаются."""
    value=value.strip().lower()
    value=re.sub(r'^https?://','',value).rstrip('/')
    try:value=value.encode('idna').decode('ascii')
    except UnicodeError:raise ValueError('Некорректный домен')
    labels=value.split('.')
    if len(value)>253 or len(labels)<2 or labels[-1].isdigit() or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',x) for x in labels):raise ValueError('Введите домен без порта и пути, например hub.example.ru')
    return value


def https_nginx_config(domain,port,tls=False,tls_port=443,public_port=443):
    """Конфигурация только хаба: ACME, поток без буферизации, доверенные заголовки прокси."""
    domain=https_domain(domain);port=int(port)
    if not 1<=port<=65535:raise ValueError('Неверный порт хаба')
    if not 1<=int(tls_port)<=65535 or not 1<=int(public_port)<=65535:raise ValueError('Неверный порт HTTPS')
    public_url='https://'+domain+(':'+str(public_port) if public_port!=443 else '')
    challenge='location /.well-known/acme-challenge/ { root /var/lib/mediahub/acme; }'
    proxy=f'''location / {{
        proxy_pass http://127.0.0.1:{port};
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_buffering off;
        proxy_request_buffering off;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }}'''
    upload=proxy.replace('location / {','location = /api/games/upload {\n        client_max_body_size 4097m;')
    workspace_upload=proxy.replace('location / {','location = /api/workspace/upload {\n        client_max_body_size 2049m;')
    http=f'server {{ listen 80; listen [::]:80; server_name {domain}; {challenge} '
    if not tls:return http+'location / { return 404; } }\n'
    return http+f'location / {{ return 301 {public_url}$request_uri; }} }}\n'+f'''server {{
    listen {tls_port} ssl; listen [::]:{tls_port} ssl; server_name {domain};
    ssl_certificate /etc/letsencrypt/live/{domain}/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/{domain}/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    error_page 497 =307 {public_url}$request_uri;
    client_max_body_size 32m;
    {upload}
    {workspace_upload}
    {proxy}
}}
'''


def workspace_configure_https():
    """После штатного обновления добавить потоковую загрузку файлов в действующий HTTPS-сайт."""
    state = _load_json(STATE_DIR / 'https.json', {})
    main = Path('/etc/nginx/sites-available/mediahub-https')
    if not isinstance(state, dict) or not state.get('active') or not main.is_file():
        return {'active': False, 'message': 'HTTPS хаба не настроен'}
    original = main.read_text(encoding='utf-8')
    if 'location = /api/workspace/upload' in original:
        return {'active': True, 'message': 'Загрузка Workspace через HTTPS уже настроена'}
    if '    location / {' not in original:
        raise RuntimeError('Не найдена точка вставки в HTTPS-конфигурации MediaHUB')
    port = int(read_env_file().get('MEDIAHUB_PORT') or 8090)
    if not 1 <= port <= 65535:
        raise ValueError('Неверный порт MediaHUB')
    upload = f'''    location = /api/workspace/upload {{
        client_max_body_size 2049m;
        proxy_pass http://127.0.0.1:{port};
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_request_buffering off;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }}
'''
    updated = original.replace('    location / {', upload + '    location / {', 1)
    backup = main.with_name('mediahub-https.workspace-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '.bak')
    shutil.copy2(main, backup)
    temporary = main.with_name('mediahub-https.workspace-tmp')
    try:
        temporary.write_text(updated, encoding='utf-8')
        temporary.replace(main)
        for args in (['nginx', '-t'], ['systemctl', 'reload', 'nginx']):
            result = subprocess.run(args, text=True, capture_output=True, timeout=30)
            if result.returncode:
                raise RuntimeError((result.stderr or result.stdout)[-400:])
    except Exception:
        temporary.write_text(original, encoding='utf-8')
        temporary.replace(main)
        subprocess.run(['nginx', '-t'], capture_output=True, timeout=30)
        subprocess.run(['systemctl', 'reload', 'nginx'], capture_output=True, timeout=30)
        raise
    return {'active': True, 'message': 'Загрузка Workspace через HTTPS настроена'}


def games_https_nginx_config(domain,backend_port=8091,tls_port=8092):
    """Отдельный HTTPS-origin игр с существующим сертификатом хаба."""
    domain=https_domain(domain);backend_port=int(backend_port);tls_port=int(tls_port)
    if not 1024<=backend_port<=65535 or not 1024<=tls_port<=65535 or backend_port==tls_port:raise ValueError('Неверные порты игрового сервера')
    return f'''server {{
    listen {tls_port} ssl; listen [::]:{tls_port} ssl; server_name {domain};
    ssl_certificate /etc/letsencrypt/live/{domain}/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/{domain}/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    access_log off;
    gzip on;
    gzip_vary on;
    gzip_min_length 1024;
    gzip_comp_level 2;
    gzip_types application/wasm application/octet-stream;
    location / {{
        proxy_pass http://127.0.0.1:{backend_port};
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_buffering off;
        proxy_read_timeout 3600s;
    }}
}}
'''


def games_configure_https():
    """Подключить HTTPS игр и потоковые маршруты больших загрузок хаба."""
    state_file=STATE_DIR/'games-https.json';main=Path('/etc/nginx/sites-available/mediahub-https')
    try:state=json.loads((STATE_DIR/'https.json').read_text())
    except (OSError,ValueError):return {'active':False,'message':'Сначала настройте HTTPS хаба'}
    if not state.get('active') or not main.is_file():return {'active':False,'message':'Сначала настройте HTTPS хаба'}
    domain=https_domain(state.get('domain',''));env=read_env_file()
    backend=int(env.get('MEDIAHUB_GAMES_PORT') or 8091);tls_port=int(env.get('MEDIAHUB_GAMES_HTTPS_PORT') or 8092)
    hub_port=int(env.get('MEDIAHUB_PORT') or 8090)
    if tls_port in {hub_port,int(state.get('listenPort') or 443)}:raise ValueError('HTTPS-порт игр должен отличаться от портов хаба')
    for name in ('fullchain.pem','privkey.pem'):
        if not (Path('/etc/letsencrypt/live')/domain/name).is_file():raise ValueError('Не найден действующий сертификат хаба')
    conf=Path('/etc/nginx/sites-available/mediahub-games');link=Path('/etc/nginx/sites-enabled/mediahub-games')
    previous=conf.read_text() if conf.exists() else None;original=main.read_text();linked=link.is_symlink()
    try:
        conf.write_text(games_https_nginx_config(domain,backend,tls_port))
        if not link.exists():link.symlink_to(conf)
        updated=original
        if 'location = /api/games/upload' not in updated:
            upload=f'''    location = /api/games/upload {{
        client_max_body_size 4097m;
        proxy_pass http://127.0.0.1:{hub_port};
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_request_buffering off;
        proxy_read_timeout 900s;
        proxy_send_timeout 900s;
    }}
'''
            if '    location / {' not in updated:raise ValueError('Не удалось определить HTTPS-конфигурацию портала')
            updated=updated.replace('    location / {',upload+'    location / {',1)
        if 'location = /api/workspace/upload' not in updated:
            workspace_upload=f'''    location = /api/workspace/upload {{
        client_max_body_size 2049m;
        proxy_pass http://127.0.0.1:{hub_port};
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_request_buffering off;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }}
'''
            if '    location / {' not in updated:raise ValueError('Не удалось определить HTTPS-конфигурацию портала')
            updated=updated.replace('    location / {',workspace_upload+'    location / {',1)
        if updated!=original:main.write_text(updated)
        for args in (['nginx','-t'],['systemctl','reload','nginx']):
            result=subprocess.run(args,capture_output=True,text=True,timeout=30)
            if result.returncode:raise RuntimeError((result.stderr or result.stdout)[-400:])
        result={'active':True,'url':'https://'+domain+(':'+str(tls_port) if tls_port!=443 else ''),'port':tls_port,
            'message':'HTTPS игр настроен. Для доступа через интернет пробросьте TCP '+str(tls_port)+' на этот же порт сервера'}
        state_file.write_text(json.dumps(result,ensure_ascii=False));return result
    except Exception:
        main.write_text(original)
        if previous is None:
            if not linked and link.is_symlink():link.unlink()
            conf.unlink(missing_ok=True)
        else:conf.write_text(previous)
        subprocess.run(['nginx','-t'],capture_output=True,timeout=30)
        subprocess.run(['systemctl','reload','nginx'],capture_output=True,timeout=30)
        raise


def https_nextcloud_certificate(domain,container,command):
    """Выпустить сертификат в Nextcloud LXC, сохранить его сайт и включить порт 443."""
    domain=https_domain(domain);container=int(container)
    if container<1:raise ValueError('Неверный номер контейнера Nextcloud')
    def inside(args,timeout=300):
        """Выполнить команду только в выбранном контейнере через Proxmox."""
        return command(['pct','exec',str(container),'--',*args],timeout)
    inside(['test','-f','/var/www/nextcloud/occ'],30)
    original=inside(['cat','/etc/nginx/sites-available/nextcloud'],30).stdout
    if re.search(r'listen\s+443\b',original) and '/etc/letsencrypt/live/'+domain+'/fullchain.pem' not in original:raise RuntimeError('У Nextcloud уже есть другая конфигурация HTTPS; автоматическая замена отменена')
    backup='/etc/nginx/sites-available/nextcloud.mediahub-'+str(int(time.time()))+'.bak'
    inside(['cp','-a','/etc/nginx/sites-available/nextcloud',backup],30)
    inside(['apt-get','update','-qq']);inside(['apt-get','install','-y','-qq','certbot'],600)
    try:
        if 'location ^~ /.well-known/acme-challenge/' not in original:
            updated=original.replace('    location ^~ /.well-known {','    location ^~ /.well-known/acme-challenge/ { root /var/www/nextcloud; try_files $uri =404; }\n\n    location ^~ /.well-known {',1)
            if updated==original:raise RuntimeError('Не найдена ожидаемая конфигурация Nextcloud; автоматическая правка отменена')
            inside(['python3','-c',"from pathlib import Path; import sys; Path('/etc/nginx/sites-available/nextcloud').write_text(sys.argv[1])",updated],30)
        inside(['nginx','-t'],30);inside(['systemctl','reload','nginx'],30)
        inside(['certbot','certonly','--webroot','-w','/var/www/nextcloud','-d',domain,'--cert-name',domain,'--non-interactive','--agree-tos','--register-unsafely-without-email'],240)
        current=inside(['cat','/etc/nginx/sites-available/nextcloud'],30).stdout
        if not re.search(r'listen\s+443\b',current):
            current=current.replace('server {','server {\n    listen 443 ssl;\n    listen [::]:443 ssl;\n    ssl_certificate /etc/letsencrypt/live/'+domain+'/fullchain.pem;\n    ssl_certificate_key /etc/letsencrypt/live/'+domain+'/privkey.pem;\n    ssl_protocols TLSv1.2 TLSv1.3;',1)
            inside(['python3','-c',"from pathlib import Path; import sys; Path('/etc/nginx/sites-available/nextcloud').write_text(sys.argv[1])",current],30)
        inside(['nginx','-t'],30);inside(['systemctl','reload','nginx'],30)
        inside(['su','-s','/bin/sh','www-data','-c','php /var/www/nextcloud/occ config:system:set overwrite.cli.url --value=https://'+domain],60)
        inside(['python3','-c',"from pathlib import Path; p=Path('/etc/letsencrypt/renewal-hooks/deploy/mediahub-nginx'); p.parent.mkdir(parents=True,exist_ok=True); p.write_text('#!/bin/sh\\nnginx -t && systemctl reload nginx\\n'); p.chmod(0o755)"],30)
        inside(['systemctl','enable','--now','certbot.timer'],30)
    except Exception:
        inside(['cp','-a',backup,'/etc/nginx/sites-available/nextcloud'],30)
        inside(['nginx','-t'],30);inside(['systemctl','reload','nginx'],30);raise
    https_copy_nextcloud_certificate(domain,container,command)


def https_copy_nextcloud_certificate(domain,container,command):
    """Скопировать сертификат LXC на хост без вывода ключа в журнал и без хранения в проекте."""
    domain=https_domain(domain);directory=Path('/etc/letsencrypt/live')/domain;directory.mkdir(parents=True,exist_ok=True)
    changed=False;pending=[]
    for name,mode in [('fullchain.pem',0o644),('privkey.pem',0o600)]:
        value=command(['pct','exec',str(int(container)),'--','cat','/etc/letsencrypt/live/'+domain+'/'+name],30).stdout
        if not value.startswith('-----BEGIN '):raise RuntimeError('Не удалось прочитать сертификат Nextcloud')
        path=directory/name
        temporary=path.with_suffix('.tmp');temporary.write_text(value);temporary.chmod(mode);pending.append((temporary,path,value))
    try:
        certificate=command(['openssl','x509','-in',str(pending[0][0]),'-pubkey','-noout'],30).stdout
        key=command(['openssl','pkey','-in',str(pending[1][0]),'-pubout'],30).stdout
        if certificate.strip()!=key.strip():raise RuntimeError('Ключ и сертификат Nextcloud не совпадают')
        command(['openssl','x509','-in',str(pending[0][0]),'-noout','-checkhost',domain],30)
        command(['openssl','x509','-in',str(pending[0][0]),'-noout','-checkend','86400'],30)
        for temporary,path,value in pending:
            if not path.exists() or path.read_text()!=value:temporary.replace(path);changed=True
    finally:
        for temporary,path,value in pending:temporary.unlink(missing_ok=True)
    return changed


def https_sync_nextcloud():
    """После автопродления в LXC обновить сертификат хаба; вызов из системного таймера."""
    state=json.loads((STATE_DIR/'https.json').read_text())
    if not state.get('active') or not state.get('nextcloudContainer'):return 0
    def command(args,timeout=30):
        """Команда обновления без вывода сертификатов и ключей в журнал."""
        result=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
        if result.returncode:raise RuntimeError('Не удалось обновить сертификат из Nextcloud')
        return result
    if https_copy_nextcloud_certificate(state['domain'],state['nextcloudContainer'],command):
        command(['nginx','-t']);command(['systemctl','reload','nginx'])
    return 0


def https_job(domain,public_port=443,nextcloud_container=0):
    """Выдать сертификат домена, включить HTTPS и автопродление; при ошибке вернуть прежний nginx."""
    domain=https_domain(domain);public_port=int(public_port)
    if not 1<=public_port<=65535:raise ValueError('Неверный внешний порт HTTPS')
    ensure_state_dir();status=STATE_DIR/'https.json'
    def save(**values):
        """Атомарно сохранить статус для интерфейса."""
        try:state=json.loads(status.read_text(encoding='utf-8'))
        except (OSError,ValueError):state={}
        state.update(values);temporary=status.with_suffix('.tmp');temporary.write_text(json.dumps(state,ensure_ascii=False),encoding='utf-8');temporary.replace(status)
    def command(args,timeout=300):
        """Системная команда с ограниченным временем и короткой диагностикой."""
        result=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
        if result.returncode:raise RuntimeError((result.stderr or result.stdout or 'Команда завершилась с ошибкой')[-2500:])
        return result
    conf=Path('/etc/nginx/sites-available/mediahub-https');link=Path('/etc/nginx/sites-enabled/mediahub-https');previous=None;changed=False
    with LOCK_FILE.open('w') as lock:
        try:fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return 2
        save(running=True,requestedDomain=domain,requestedPort=public_port,requestedNextcloudContainer=int(nextcloud_container),message='Проверяю домен и настраиваю HTTPS')
        write_state(running=True,component='https',progress=0,ok=None,message='Настраиваю HTTPS')
        try:
            env=read_env_file()
            backend_port=int(env.get('MEDIAHUB_PORT') or 8090);tls_port=8443 if public_port==backend_port else public_port
            if tls_port==backend_port:raise RuntimeError('Выберите другой внешний порт HTTPS')
            save(requestedListenPort=tls_port)
            command(['apt-get','update','-qq'])
            command(['apt-get','install','-y','-qq','nginx','certbot'],timeout=600)
            if nextcloud_container:
                save(message='Получаю общий сертификат в Nextcloud и включаю его HTTPS')
                https_nextcloud_certificate(domain,nextcloud_container,command)
            previous=conf.read_text() if conf.exists() else None
            if link.exists() and (not link.is_symlink() or link.resolve()!=conf):raise RuntimeError('Файл mediahub-https уже занят другой конфигурацией')
            webroot=Path('/var/lib/mediahub/acme');webroot.mkdir(parents=True,exist_ok=True)
            conf.write_text(https_nginx_config(domain,env.get('MEDIAHUB_PORT') or 8090));changed=True
            if not link.exists():link.symlink_to(conf)
            command(['nginx','-t'],30);command(['systemctl','enable','--now','nginx'],30);command(['systemctl','reload','nginx'],30)
            if not nextcloud_container:
                import secrets
                proof=secrets.token_hex(24);challenge=webroot/'.well-known/acme-challenge';challenge.mkdir(parents=True,exist_ok=True);probe=challenge/('mediahub-'+proof);probe.write_text(proof)
                try:
                    check=command(['curl','--noproxy','*','--fail','--silent','--show-error','--max-time','15','http://'+domain+'/.well-known/acme-challenge/'+probe.name],20)
                    if check.stdout.strip()!=proof:raise RuntimeError('Домен открывает другой сайт. Выберите свободный поддомен и направьте его на этот хаб')
                finally:probe.unlink(missing_ok=True)
                save(message='Получаю сертификат: домен должен вести на сервер, порт 80 доступен из интернета')
                command(['certbot','certonly','--webroot','-w',str(webroot),'-d',domain,'--cert-name',domain,'--non-interactive','--agree-tos','--register-unsafely-without-email'],240)
            conf.write_text(https_nginx_config(domain,backend_port,True,tls_port,public_port))
            command(['nginx','-t'],30);command(['systemctl','reload','nginx'],30)
            if nextcloud_container:
                Path('/etc/systemd/system/mediahub-certificate-sync.service').write_text('[Unit]\nDescription=Sync MediaHub certificate from Nextcloud\n[Service]\nType=oneshot\nExecStart=/opt/mediahub/venv/bin/python /opt/mediahub/system_setup.py https-sync-nextcloud\n')
                Path('/etc/systemd/system/mediahub-certificate-sync.timer').write_text('[Unit]\nDescription=Refresh MediaHub certificate\n[Timer]\nOnBootSec=5min\nOnUnitActiveSec=1h\n[Install]\nWantedBy=timers.target\n')
                command(['systemctl','daemon-reload'],30);command(['systemctl','enable','--now','mediahub-certificate-sync.timer'],30)
            else:
                hooks=Path('/etc/letsencrypt/renewal-hooks/deploy');hooks.mkdir(parents=True,exist_ok=True)
                hook=hooks/'mediahub-nginx';hook.write_text('#!/bin/sh\nnginx -t && systemctl reload nginx\n');hook.chmod(0o755)
                command(['systemctl','enable','--now','certbot.timer'],30)
            url='https://'+domain+(':'+str(public_port) if public_port!=443 else '')
            save(domain=domain,url=url,publicPort=public_port,listenPort=tls_port,nextcloudContainer=int(nextcloud_container),active=True,running=False,message='HTTPS настроен на сервере. Пробросьте TCP '+str(public_port)+' на порт '+str(tls_port)+' этого сервера. Сертификат продлевается автоматически')
            write_state(running=False,component='https',progress=100,ok=True,message='HTTPS настроен: '+url);return 0
        except Exception as error:
            if changed:
                if previous is not None:conf.write_text(previous)
                else:
                    if link.is_symlink():link.unlink()
                    conf.unlink(missing_ok=True)
                try:command(['nginx','-t'],30);command(['systemctl','reload','nginx'],30)
                except Exception:pass
            message='Не удалось включить HTTPS. Проверьте DNS домена и маршрут проверки сертификата по TCP 80 на сервер. '+str(error)
            save(running=False,message=message);write_state(running=False,component='https',ok=False,message=message);return 1


def main() -> int:
    """Запустить системную задачу с общей блокировкой установки и обновления."""
    if len(sys.argv)==2 and sys.argv[1]=='https-sync-nextcloud':return https_sync_nextcloud()
    if len(sys.argv) in {3,4,5} and sys.argv[1]=='https':return https_job(sys.argv[2],int(sys.argv[3]) if len(sys.argv)>=4 else 443,int(sys.argv[4]) if len(sys.argv)==5 else 0)
    if len(sys.argv) == 2 and sys.argv[1] == "connect":
        ensure_state_dir()
        try:
            with LOCK_FILE.open('w') as lock:
                fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
                write_state(running=True,component='connect',progress=0,message='Подключаю сервисы')
                connect_services()
                write_state(running=False,ok=True,component='connect',progress=100,message='Сервисы подключены')
            return 0
        except BlockingIOError:
            log('Другая системная задача уже выполняется')
            return 2
        except Exception as error:
            log(f"Не удалось связать сервисы: {error}")
            write_state(running=False,ok=False,component='connect',message='Не удалось связать сервисы: '+str(error))
            return 1
    if len(sys.argv) >= 2 and sys.argv[1] == "storage-pool":
        return storage_pool_job()
    if len(sys.argv) >= 2 and sys.argv[1] == "workspace-prepare":
        return workspace_prepare_job()
    if len(sys.argv) < 3 or sys.argv[1] != "install":
        print("Usage: system_setup.py install <component|recommended> | storage-pool | workspace-prepare")
        return 2
    return install_job(sys.argv[2])


def connect_services() -> None:
    """Связать локальные сервисы через их схемы API без повторного создания записей."""
    ports={"radarr":7878,"sonarr":8989,"prowlarr":9696}
    keys={}
    for name in ports:
        for attempt in range(60):
            try:
                key=ET.parse(Path('/var/lib')/name/'config.xml').getroot().findtext('ApiKey')
                if key:
                    req=urllib.request.Request(f'http://127.0.0.1:{ports[name]}/api/{"v1" if name=="prowlarr" else "v3"}/system/status',headers={'X-Api-Key':key})
                    with urllib.request.urlopen(req,timeout=5) as response: json.load(response)
                    keys[name]=key;break
            except Exception: time.sleep(2)
        else: raise RuntimeError(f'{name} не готов после ожидания')

    def api(name,route,payload=None):
        """Выполнить ограниченный по времени запрос к локальному API."""
        data=None if payload is None else json.dumps(payload).encode()
        req=urllib.request.Request(f'http://127.0.0.1:{ports[name]}/api/{"v1" if name=="prowlarr" else "v3"}/{route}',data=data,headers={'X-Api-Key':keys[name],'Content-Type':'application/json'})
        with urllib.request.urlopen(req,timeout=30) as response:
            body=response.read();return json.loads(body) if body else None

    def create_from_schema(name,route,implementation,title,values,extra):
        """Заполнить схему сервиса, сохраняя значения полей будущих версий API."""
        existing=api(name,route)
        if any(x.get('name')==title for x in existing):return
        schema=next((x for x in api(name,route+'/schema') if x.get('implementation')==implementation),None)
        if not schema:raise RuntimeError(f'Нет схемы {implementation} в {name}')
        schema.pop('id',None);schema.update(name=title,**extra)
        for field in schema.get('fields',[]):
            if field['name'] in values:field['value']=values[field['name']]
        api(name,route,schema)

    # MediaHUB и Servarr подключаются с localhost. Внешний Web UI qBittorrent
    # сохраняет стандартную авторизацию; её отключение для сети не требуется.
    root=media_root()
    for category in ('movies','tv','anime','manual'):
        data=urllib.parse.urlencode({'category':category,'savePath':str(root/'inbox'/category)}).encode()
        req=urllib.request.Request('http://127.0.0.1:8080/api/v2/torrents/createCategory',data=data)
        try:
            with urllib.request.urlopen(req,timeout=10):pass
        except urllib.error.HTTPError as error:
            if error.code!=409:raise
    for name,folders,category in (('radarr',['movies'],'movies'),('sonarr',['tv','anime'],'tv')):
        existing={x.get('path') for x in api(name,'rootfolder')}
        for folder in folders:
            path=str(root/folder)
            if path not in existing:api(name,'rootfolder',{'path':path})
        create_from_schema(name,'downloadclient','QBittorrent','MediaHUB qBittorrent',
            {'host':'127.0.0.1','port':8080,'useSsl':False,'username':'','password':'','movieCategory':category,'tvCategory':category},
            {'enable':True,'priority':1,'removeCompletedDownloads':True,'removeFailedDownloads':True})
        create_from_schema('prowlarr','applications',name.capitalize(),f'MediaHUB {name.capitalize()}',
            {'prowlarrUrl':'http://127.0.0.1:9696','baseUrl':f'http://127.0.0.1:{ports[name]}','apiKey':keys[name]},
            {'syncLevel':'fullSync'})
    # API-ключи записываются только в локальный root-only файл.
    current=ENV_FILE.read_text().splitlines()
    for name,key in keys.items():
        variable=name.upper()+'_API_KEY'
        current=[line for line in current if not line.startswith(variable+'=')]
        current.append(variable+'='+key)
    temporary=ENV_FILE.with_suffix('.tmp');temporary.write_text('\n'.join(current)+'\n');temporary.chmod(0o600);temporary.replace(ENV_FILE)
    log('Сервисы связаны. Добавьте нужные источники в Prowlarr; ключи сервисов вводить не нужно.')


if __name__ == "__main__":
    raise SystemExit(main())
