#!/usr/bin/env python3
"""Portable CLI for Savkin's original COD3 RU v1.0 patch package.

Works with the same manifest and VCDIFF deltas as the Windows installer.
No game data is included. This module never downloads anything.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import platform as host_platform
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
from pathlib import Path, PureWindowsPath

VERSION = "1.0-portable-rc.2"
CHUNK = 1024 * 1024
HEX = re.compile(r"[0-9a-fA-F]{64}\Z")
MODES = {"PS2": "iso", "PS3": "folder", "XBOX360": "folder"}


class InstallError(Exception):
    pass


def fail(message):
    raise InstallError(message)


def strict_json(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            fail(f"Повторяющееся поле JSON: {key}")
        result[key] = value
    return result


def read_json(path):
    try:
        with path.open("r", encoding="utf-8-sig") as stream:
            return json.load(stream, object_pairs_hook=strict_json)
    except (OSError, ValueError, UnicodeError) as err:
        fail(f"Не удалось прочитать {path}: {err}")


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            data = stream.read(CHUNK)
            if not data:
                return digest.hexdigest()
            digest.update(data)


def integer(value, label):
    if type(value) is not int or value < 0 or value >= 1 << 63:
        fail(f"Недопустимое число: {label}")
    return value


def hash_field(value, label):
    if not isinstance(value, str) or not HEX.fullmatch(value):
        fail(f"Недопустимая SHA-256: {label}")
    return value.lower()


def windows_reserved_component(part):
    # Explicit, host-independent DOS device names; pathlib's is_reserved()
    # was removed in Python 3.15. Windows ignores extensions and spaces
    # immediately before the extension when resolving these names.
    stem = part.split(".", 1)[0].rstrip(" ").upper()
    return (stem in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
            or re.fullmatch(r"(?:COM|LPT)[1-9¹²³]", stem) is not None)


def relative_parts(value):
    if not isinstance(value, str) or not value:
        fail("Пустой путь в манифесте")
    # Windows original accepts both separators; never accept rooted paths,
    # drives, traversal, alternate data streams or trailing dots/spaces.
    win = PureWindowsPath(value)
    parts = value.replace("\\", "/").split("/")
    if win.drive or win.root or any(
        p in ("", ".", "..") or p.endswith((" ", "."))
        or any(ord(c) < 32 or c in ':<>|"*?' for c in p)
        or windows_reserved_component(p)
        for p in parts
    ):
        fail(f"Недопустимый путь в манифесте: {value!r}")
    return parts


def child(root, value):
    path = root
    for part in relative_parts(value):
        path = path / part
        # Reject internal symlinks, including dangling links.
        if path.is_symlink():
            fail(f"Символическая ссылка в пути: {path}")
    if not path.resolve().is_relative_to(root):
        fail(f"Путь выходит за пределы папки: {value}")
    return path


def require_file(path):
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            fail(f"Не обычный файл: {path}")
    except OSError:
        fail(f"Не найден файл: {path}")


def check(path, size, digest, label):
    require_file(path)
    if path.stat().st_size != size or sha(path) != digest:
        fail(f"Файл не подходит или повреждён: {label}. Нужна поддерживаемая версия игры.")


def check_digest(path, digest, label):
    require_file(path)
    if sha(path) != digest:
        fail(f"Неверная SHA-256: {label}")


def entry(raw, *, offsets=False, aggregate=False):
    if not isinstance(raw, dict):
        fail("Неверная запись манифеста")
    name = raw.get("path")
    relative_parts(name)
    modified = raw.get("modified", False)
    if type(modified) is not bool:
        fail(f"Неверный признак modified: {name}")
    result = dict(path=name, modified=modified)
    for key in ("source_size", "size"):
        result[key] = integer(raw.get(key), f"{name}: {key}")
    for key in ("source_sha256", "sha256"):
        result[key] = hash_field(raw.get(key), f"{name}: {key}")
    if offsets:
        for key in ("source_offset", "offset"):
            result[key] = integer(raw.get(key), f"{name}: {key}")
    if modified and ("patch" in raw and raw.get("patch")):
        relative_parts(raw["patch"])
        result["patch"] = raw["patch"]
        result["patch_sha256"] = hash_field(raw.get("patch_sha256"), f"{name}: patch_sha256")
    if not aggregate and not modified and (result["size"] != result["source_size"] or result["sha256"] != result["source_sha256"]):
        fail(f"Неизменяемый файл имеет разные хеши или размеры: {name}")
    return result


def validate_paths(files):
    seen = set()
    for f in files:
        key = "/".join(relative_parts(f["path"])).casefold()
        if key in seen:
            fail(f"Повторяющийся путь: {f['path']}")
        seen.add(key)
    for key in seen:
        parts = key.split("/")
        if any("/".join(parts[:i]) in seen for i in range(1, len(parts))):
            fail(f"Конфликт файла и каталога: {key}")


def need_patch(f):
    if not f.get("patch") or not f.get("patch_sha256"):
        fail(f"Нет данных патча: {f['path']}")


def platforms(package):
    raw = read_json(package / "manifest.json")
    if not isinstance(raw, dict) or raw.get("version") != "1.0" or not isinstance(raw.get("platforms"), list):
        fail("Неверный комплект патчей. Поддерживается manifest.json версии 1.0.")
    result = {}
    for p in raw["platforms"]:
        if not isinstance(p, dict) or not isinstance(p.get("platform"), str):
            fail("Неверная платформа в манифесте")
        key = p["platform"].upper()
        if key not in MODES or key in result or p.get("mode") != MODES[key]:
            fail(f"Недопустимая или повторная платформа: {key}")
        if not isinstance(p.get("files"), list) or not p["files"]:
            fail(f"Нет списка файлов: {key}")
        files = [entry(f, aggregate=p.get("iso_files") is not None) for f in p["files"]]
        validate_paths(files)
        total = integer(p.get("total_bytes"), key + ": total_bytes")
        if total != sum(f["size"] for f in files):
            fail(f"Размер результата не совпадает с манифестом: {key}")
        if p["mode"] == "iso" and len(files) != 1:
            fail("Неверный список файлов ISO")
        data = dict(platform=p["platform"], label=str(p.get("label") or p["platform"]),
                    mode=p["mode"], total_bytes=total, files=files)
        if p.get("iso_files") is not None:
            if p["mode"] != "iso" or not isinstance(p["iso_files"], list) or not p["iso_files"]:
                fail("Неверный план сборки ISO")
            ordered = sorted((entry(f, offsets=True) for f in p["iso_files"]), key=lambda f: f["offset"])
            validate_paths(ordered)
            end = 0
            gaps = []
            for f in ordered:
                if f["offset"] < end or f["offset"] + f["size"] > total or f["source_offset"] + f["source_size"] > files[0]["source_size"]:
                    fail(f"Неверные границы файла в ISO: {f['path']}")
                if f["offset"] > end:
                    gaps.append((end, f["offset"] - end))
                end = f["offset"] + f["size"]
                if f["modified"]:
                    need_patch(f)
            if end < total:
                gaps.append((end, total - end))
            relative_parts(p.get("iso_template"))
            data.update(iso_files=ordered, gaps=gaps, iso_template=p["iso_template"],
                        iso_template_sha256=hash_field(p.get("iso_template_sha256"), "iso_template"))
        else:
            for f in files:
                if f["modified"]:
                    need_patch(f)
        result[key] = data
    if not result:
        fail("В комплекте нет поддерживаемых платформ")
    return result


def copy_bytes(source, target, count):
    while count:
        block = source.read(min(CHUNK, count))
        if not block:
            fail("Файл неожиданно закончился")
        target.write(block)
        count -= len(block)


def read_exact(stream, count):
    data = stream.read(count)
    if len(data) != count:
        fail("Обрезанный шаблон ISO")
    return data


def apply_template(template, target, total, gaps):
    with gzip.open(template, "rb") as stream:
        if read_exact(stream, 8) != b"COD3ISO1":
            fail("Неверная сигнатура шаблона ISO")
        size, count = struct.unpack("<qi", read_exact(stream, 12))
        if size != total or count != len(gaps):
            fail("Неверный размер/число промежутков шаблона ISO")
        for offset, length in gaps:
            if struct.unpack("<qq", read_exact(stream, 16)) != (offset, length):
                fail("Неверные границы структуры ISO")
            if target is not None:
                target.seek(offset)
                copy_bytes(stream, target, length)
            else:
                while length:
                    block = read_exact(stream, min(length, CHUNK))
                    length -= len(block)
        if stream.read(1):
            fail("Лишние данные в шаблоне ISO")


def verify_inputs(package, p, source, check_structure=True):
    print("Проверяю исходную игру и комплект патчей…", flush=True)
    for i, f in enumerate(p["files"], 1):
        path = source if p["mode"] == "iso" else child(source, f["path"])
        check(path, f["source_size"], f["source_sha256"], f["path"])
        print(f"Исходник {i}/{len(p['files'])}: {f['path']}", flush=True)
    patch_entries = p.get("iso_files", p["files"])
    for f in patch_entries:
        if f["modified"]:
            check_digest(child(package, f["patch"]), f["patch_sha256"], f["patch"])
    if "iso_files" in p:
        template = child(package, p["iso_template"])
        check_digest(template, p["iso_template_sha256"], p["iso_template"])
        if check_structure:
            apply_template(template, None, p["total_bytes"], p["gaps"])
    print("Исходная версия подходит, комплект патчей проверен.", flush=True)


def verify_result(p, source):
    for i, f in enumerate(p["files"], 1):
        path = source if p["mode"] == "iso" else child(source, f["path"])
        check(path, f["size"], f["sha256"], f["path"])
        print(f"Результат {i}/{len(p['files'])}: {f['path']}", flush=True)
    print("Все файлы из манифеста совпадают с релизом побайтно.", flush=True)


def native_tool(explicit):
    if explicit:
        path = Path(explicit).expanduser().resolve(strict=True)
    else:
        platform_name = host_platform.system().lower()
        arch = host_platform.machine().lower()
        native = Path(__file__).resolve().parent / "native"
        mapping = {"linux": {"x86_64": "linux-x86_64", "amd64": "linux-x86_64"},
                   "darwin": {"arm64": "macos-arm64", "aarch64": "macos-arm64", "x86_64": "macos-x86_64"}}
        tag = mapping.get(platform_name, {}).get(arch)
        path = native / tag / "xdelta3" if tag else None
        if path and path.is_file():
            index = read_json(native / "sha256.json")
            if not isinstance(index, dict):
                fail("Неверный индекс контрольных сумм нативного декодера")
            check_digest(path, hash_field(index.get(tag), "native xdelta3"), str(path))
        else:
            found = shutil.which("xdelta3")
            if not found:
                fail("Не найден xdelta3. Установите его (Linux: пакет xdelta3, macOS: brew install xdelta) или укажите --xdelta /путь/xdelta3.")
            path = Path(found).resolve(strict=True)
    require_file(path)
    env = os.environ.copy()
    env.pop("XDELTA", None)
    if not os.access(path, os.X_OK):
        fail(f"xdelta3 не исполняемый: {path}")
    ret = subprocess.run([str(path), "-V"], capture_output=True, env=env, timeout=15)
    version = (ret.stdout + ret.stderr).decode("utf-8", "replace")
    if ret.returncode or not re.search(r"Xdelta version 3\.|xdelta3.*?3\.", version, re.IGNORECASE):
        fail("Не удалось подтвердить, что выбранная утилита — xdelta3 версии 3.x.")
    print("Декодер: " + version.splitlines()[0], flush=True)
    return path, env


def run_delta(tool, env, source, patch, target):
    # Disable external compression/recompression and shell interpretation.
    # This package contains binary deltas over the exact bytes verified above.
    proc = subprocess.run([str(tool), "-d", "-D", "-R", "-s", str(source), str(patch), str(target)],
                          capture_output=True, env=env)
    if proc.returncode:
        fail(f"Ошибка xdelta3 ({proc.returncode}): " + proc.stderr.decode("utf-8", "replace")[-2000:])


def validate_output(package, source, raw, p):
    candidate = Path(raw).expanduser().absolute()
    if os.path.lexists(candidate):
        fail("Путь результата уже существует. Выберите новое имя/папку.")
    parent = candidate.parent.resolve(strict=True)
    if not parent.is_dir():
        fail("Родительский каталог результата не существует")
    output = parent / candidate.name
    # On a case-insensitive filesystem, path spelling need not be canonical.
    # Check directory identities as well as lexical containment.
    for protected in (source, package):
        if protected.is_dir() and any(a.samefile(protected) for a in (parent, *parent.parents)):
            fail("Результат не должен находиться внутри исходной игры или комплекта патчей.")
    if (output == source or output.is_relative_to(source) or source.is_relative_to(output)
            or output == package or output.is_relative_to(package) or package.is_relative_to(output)):
        fail("Исходник, комплект патчей и результат должны находиться отдельно.")
    scratch = max([64 * CHUNK] + [f["size"] + 64 * CHUNK for f in p["files"] if f["modified"] and "iso_files" not in p])
    for f in p.get("iso_files", []):
        if f["modified"]:
            scratch = max(scratch, f["source_size"] + f["size"] + 64 * CHUNK)
    if shutil.disk_usage(parent).free < p["total_bytes"] + scratch:
        fail("Недостаточно свободного места для готовой игры.")
    return output


def build_iso(package, p, source, output, tool, env, created):
    with tempfile.TemporaryDirectory(prefix=".cod3-iso-work-", dir=output.parent) as tmp:
        tmp = Path(tmp)
        with source.open("rb") as original, output.open("xb+") as target:
            created.append(output)
            target.truncate(p["total_bytes"])
            apply_template(child(package, p["iso_template"]), target, p["total_bytes"], p["gaps"])
            for i, f in enumerate(p["iso_files"], 1):
                original.seek(f["source_offset"])
                target.seek(f["offset"])
                if f["modified"]:
                    extracted, patched = tmp / "original.bin", tmp / "patched.bin"
                    with extracted.open("xb") as out:
                        copy_bytes(original, out, f["source_size"])
                    check(extracted, f["source_size"], f["source_sha256"], f["path"])
                    run_delta(tool, env, extracted, child(package, f["patch"]), patched)
                    check(patched, f["size"], f["sha256"], f["path"])
                    with patched.open("rb") as stream:
                        copy_bytes(stream, target, f["size"])
                    extracted.unlink()
                    patched.unlink()
                else:
                    copy_bytes(original, target, f["size"])
                print(f"Сборка ISO {i}/{len(p['iso_files'])}: {f['path']}", flush=True)
    verify_result(p, output)


def mkdirs(root, parent, created):
    for part in parent.relative_to(root).parts:
        root = root / part
        if not root.exists():
            root.mkdir()
            created.append(root)
        elif root.is_symlink() or not root.is_dir():
            fail(f"Недопустимый путь для записи: {root}")


def build_files(package, p, source, output, tool, env, created):
    folder = p["mode"] == "folder"
    if folder:
        output.mkdir()
        created.append(output)
    for i, f in enumerate(p["files"], 1):
        inp = child(source, f["path"]) if folder else source
        target = child(output, f["path"]) if folder else output
        if folder:
            mkdirs(output, target.parent, created)
        if f["modified"]:
            # xdelta writes only inside our private staging directory. Then copy
            # to an exclusive new file; no existing path can be overwritten.
            with tempfile.TemporaryDirectory(prefix=".cod3-delta-", dir=target.parent) as scratch:
                patched = Path(scratch) / "patched"
                run_delta(tool, env, inp, child(package, f["patch"]), patched)
                check(patched, f["size"], f["sha256"], f["path"])
                with patched.open("rb") as stream, target.open("xb") as out:
                    created.append(target)
                    copy_bytes(stream, out, f["size"])
        else:
            with inp.open("rb") as stream, target.open("xb") as out:
                created.append(target)
                copy_bytes(stream, out, f["size"])
        check(target, f["size"], f["sha256"], f["path"])
        print(f"Готово {i}/{len(p['files'])}: {f['path']}", flush=True)
    print("Все файлы из манифеста совпадают с релизом побайтно.", flush=True)


def cleanup(created):
    for path in reversed(created):
        try:
            if path.is_dir() and not path.is_symlink():
                path.rmdir()
            else:
                path.unlink(missing_ok=True)
        except OSError:
            print(f"Не удалось убрать собственный неполный результат: {path}", file=sys.stderr)


def install(package, p, source, output, tool, env):
    created = []
    try:
        if "iso_files" in p:
            build_iso(package, p, source, output, tool, env, created)
        else:
            build_files(package, p, source, output, tool, env, created)
    except BaseException:
        cleanup(created)
        raise
    print(f"Перевод установлен: {output}\nИсходная игра сохранена.", flush=True)


def parse():
    parser = argparse.ArgumentParser(description="Call of Duty 3 — русский перевод Savkin; Linux, Steam Deck, macOS CLI.")
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--package", type=Path, default=Path(__file__).resolve().parent,
                        help="папка с manifest.json и patches/ (из Windows-комплекта)")
    parser.add_argument("--platform", type=str.upper, choices=tuple(MODES), help="платформа исходной игры")
    parser.add_argument("--source", type=Path, help="исходный ISO или папка игры")
    parser.add_argument("--output", type=Path, help="новый ISO или новая папка результата")
    parser.add_argument("--xdelta", help="путь к нативному исполняемому xdelta3 (не Windows EXE)")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--list-platforms", action="store_true", help="перечислить платформы комплекта")
    modes.add_argument("--check", action="store_true", help="проверить исходник и патчи без изменения файлов")
    modes.add_argument("--verify-result", action="store_true", help="проверить уже переведённый результат")
    args = parser.parse_args()
    if not args.list_platforms and (not args.platform or not args.source):
        parser.error("укажите --platform и --source")
    if not (args.check or args.verify_result or args.list_platforms) and not args.output:
        parser.error("для установки укажите --output")
    if (args.check or args.verify_result or args.list_platforms) and args.output:
        parser.error("--output используется только для установки")
    return args


def main():
    args = parse()
    try:
        package = args.package.expanduser().resolve(strict=True)
        if not package.is_dir():
            fail("Путь комплекта должен быть каталогом")
        available = platforms(package)
        if args.list_platforms:
            for key, p in available.items():
                print(f"{key}: {p['label']} — {p['mode']}")
            return 0
        if args.platform not in available:
            fail(f"В комплекте нет платформы {args.platform}.")
        p = available[args.platform]
        source = args.source.expanduser().resolve(strict=True)
        if p["mode"] == "iso":
            require_file(source)
        elif not source.is_dir():
            fail("Для данной платформы нужна распакованная папка игры")
        if args.verify_result:
            verify_result(p, source)
            return 0
        if args.check:
            verify_inputs(package, p, source)
            return 0
        output = validate_output(package, source, args.output, p)
        tool, env = native_tool(args.xdelta)
        verify_inputs(package, p, source)
        install(package, p, source, output, tool, env)
        return 0
    except KeyboardInterrupt:
        print("Операция отменена. Исходная игра не изменена.", file=sys.stderr)
        return 130
    except (InstallError, OSError, EOFError, ValueError, subprocess.SubprocessError) as err:
        print(f"Ошибка: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
