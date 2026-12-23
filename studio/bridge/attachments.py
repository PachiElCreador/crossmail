"""Local file snapshots. Only the native picker supplies paths, never a message or a web view."""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import stat
import time
from contextlib import contextmanager
from pathlib import Path

from core import Problem, check, mail, private_dir, safe_tree, state_file, text

MAX_COUNT = 8
MAX_TOTAL = 256 * 1024 * 1024
ID = re.compile(r"[0-9a-f]{32}")
LIMIT = "Attach up to eight files, 256 MB total."
UNAVAILABLE = "An attachment is missing or changed. Remove it and select the file again."
FOLDER = ".studio-files"


def validate(files):
    check(isinstance(files, list) and len(files) <= MAX_COUNT, LIMIT)
    seen = set()
    total = 0
    for file in files:
        check(isinstance(file, dict) and set(file) == {"id", "name", "size", "sha256"}, UNAVAILABLE)
        token, name, size = file["id"], file["name"], file["size"]
        check(isinstance(token, str) and ID.fullmatch(token) and token not in seen, UNAVAILABLE)
        check(isinstance(name, str) and name and text(name, 160) == name and "/" not in name, UNAVAILABLE)
        check(isinstance(file["sha256"], str) and re.fullmatch("[0-9a-f]{64}", file["sha256"]), UNAVAILABLE)
        check(type(size) is int and 0 <= size <= MAX_TOTAL, LIMIT)
        total += size
        seen.add(token)
    check(total <= MAX_TOTAL, LIMIT)
    return total


def basename(item):
    suffix = Path(item["name"]).suffix.lower()
    return "asset" + (suffix if re.fullmatch(r"\.[a-z0-9]{1,12}", suffix) else ".bin")


def addresses(root, files):
    return [str(root / FOLDER / file["id"] / basename(file)) for file in files]


def footer(refs):
    # Older hosts see only body. Use no inline media, original paths, or dependency on a custom URL scheme.
    return "\n\nLocal files\n" + "\n".join(refs)


def transmitted(root, record):
    if not record.get("files"):
        return record["body"]
    return record["body"] + footer(addresses(root, record["files"]))


def normalize(data, root, me):
    """Decorate only Studio's exact wire format. Never follow refs, even if the sender looks familiar."""
    data.pop("_studio_files", None)
    if data["from"] != me or not isinstance(data.get("meta"), dict):
        return
    files = data["meta"].get("studio_files")
    if not files:
        return
    try:
        validate(files)
    except Problem:
        return
    refs = addresses(root, files)
    suffix = footer(refs)
    if data.get("refs") == refs and data["body"].endswith(suffix):
        data["body"] = data["body"][: -len(suffix)]
        data["_studio_files"] = files


def same_files(data, record):
    return data.get("_studio_files", []) == record.get("files", [])


def fallback(files):
    return "Attachment" if len(files) == 1 else f"{len(files)} attachments"


@contextmanager
def local_file(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        check(stat.S_ISREG(info.st_mode), "Select regular files, not folders or aliases.")
        check(info.st_size <= MAX_TOTAL, LIMIT)
        with os.fdopen(fd, "rb", closefd=False) as stream:
            yield stream, info
    finally:
        os.close(fd)


def transfer(source, expected, destination=None):
    digest = hashlib.sha256()
    remaining = expected
    while remaining:
        chunk = source.read(min(1024 * 1024, remaining))
        check(chunk, UNAVAILABLE)
        digest.update(chunk)
        if destination is not None:
            destination.write(chunk)
        remaining -= len(chunk)
    check(not source.read(1), UNAVAILABLE)
    if destination is not None:
        destination.flush()
        os.fsync(destination.fileno())
    return digest.hexdigest()


def folder(store, token):
    check(isinstance(token, str) and ID.fullmatch(token), UNAVAILABLE)
    path = store.project / "files" / token
    check(safe_tree(store.project, path), UNAVAILABLE)
    return path


def manifest(store, item):
    path = folder(store, item["id"])
    check(state_file(path / "file.json") == item, UNAVAILABLE)
    return path


def remove_staged(store, item, keep_manifest=False):
    path = folder(store, item["id"])
    try:
        (path / basename(item)).unlink(missing_ok=True)
        if not keep_manifest:
            (path / "file.json").unlink(missing_ok=True)
            path.rmdir()
    except OSError:
        # The bytes have no published reference. Cleanup can run again at next bind.
        pass


def stage(store, paths, prior):
    check(isinstance(paths, list) and paths and len(paths) <= MAX_COUNT, LIMIT)
    validate(prior)
    check(len(paths) + len(prior) <= MAX_COUNT, LIMIT)
    staged = []
    left = MAX_TOTAL - sum(item["size"] for item in prior)
    try:
        for raw in paths:
            check(isinstance(raw, str) and raw.startswith("/") and "\x00" not in raw, UNAVAILABLE)
            path = Path(raw)
            check(not path.is_symlink(), "Select the original file instead of a link.")
            with local_file(path) as (source, info):
                check(info.st_size <= left, LIMIT)
                left -= info.st_size
                extension = text(path.suffix, 14)
                name = text(path.name, 160)
                if len(path.name) > 160:
                    name = text(path.stem, 144) + "…" + extension
                item = {"id": secrets.token_hex(16), "name": name or "file", "size": info.st_size}
                directory = folder(store, item["id"])
                private_dir(directory.parent)
                directory.mkdir(mode=0o700)
                staged.append(item)
                with (directory / basename(item)).open("xb") as target:
                    os.fchmod(target.fileno(), 0o600)
                    item["sha256"] = transfer(source, info.st_size, target)
                after = os.fstat(source.fileno())
                check((after.st_size, after.st_mtime_ns) == (info.st_size, info.st_mtime_ns), UNAVAILABLE)
                check(
                    not any(
                        item["sha256"] == f["sha256"] and f["name"] == item["name"] for f in [*prior, *staged[:-1]]
                    ),
                    "This file is already attached.",
                )
                mail.atomic_json(directory / "file.json", item)
        validate(staged)
        return staged
    except (OSError, Problem) as error:
        for item in staged:
            remove_staged(store, item)
        if isinstance(error, Problem):
            raise
        raise Problem("Crossmail couldn’t copy these files. Check permissions and available space.") from None


def resolve(store, root, item, verify=True):
    """Never use a supplied name as a path. Check local provenance, size and bytes on explicit preview."""
    validate([item])
    try:
        directory = manifest(store, item)
        path = directory / basename(item)
        if not path.exists() and not path.is_symlink():
            path = Path(addresses(root, [item])[0])
            check(safe_tree(root, path), UNAVAILABLE)
        with local_file(path) as (stream, info):
            check(
                info.st_size == item["size"] and info.st_uid == os.geteuid() and info.st_nlink == 1,
                UNAVAILABLE,
            )
            if verify:
                check(transfer(stream, item["size"]) == item["sha256"], UNAVAILABLE)
        return path
    except OSError:
        raise Problem(UNAVAILABLE) from None


@contextmanager
def child_directory(parent, name):
    try:
        os.mkdir(name, mode=0o700, dir_fd=parent)
        os.fsync(parent)
    except FileExistsError:
        pass
    child = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=parent)
    try:
        st = os.fstat(child)
        check(st.st_uid == os.geteuid() and not st.st_mode & 0o077, UNAVAILABLE)
        yield child
    finally:
        os.close(child)


def discard_new(root, written):
    """Roll back files we just created if the audience changed or the batch failed before sending."""
    for path, identity in written:
        try:
            if safe_tree(root, path) and os.path.samestat(path.stat(follow_symlinks=False), identity):
                path.unlink()
                path.parent.rmdir()
        except OSError:
            pass


def publish_file(store, root, dest, item, written):
    """Install only a complete copy. Resume the same destination after a partial group send."""
    source_path = resolve(store, root, item, verify=False)
    leaf = basename(item)
    temporary = ".copy-" + item["id"]
    with child_directory(dest, item["id"]) as target:
        # The process may have stopped between link and unlink on the last
        # attempt. This private directory belongs to one immutable file ID.
        try:
            partial = os.stat(temporary, dir_fd=target, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            check(stat.S_ISREG(partial.st_mode) and partial.st_uid == os.geteuid(), UNAVAILABLE)
            os.unlink(temporary, dir_fd=target)
        try:
            os.stat(leaf, dir_fd=target, follow_symlinks=False)
        except FileNotFoundError:
            with local_file(source_path) as (source, info):
                check(info.st_size == item["size"], UNAVAILABLE)
                fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=target)
                try:
                    with os.fdopen(fd, "wb") as output:
                        check(transfer(source, item["size"], output) == item["sha256"], UNAVAILABLE)
                        identity = os.fstat(output.fileno())
                    os.link(temporary, leaf, src_dir_fd=target, dst_dir_fd=target, follow_symlinks=False)
                    written.append((root / FOLDER / item["id"] / leaf, identity))
                finally:
                    os.unlink(temporary, dir_fd=target)
                os.fsync(target)
        else:
            fd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=target)
            with os.fdopen(fd, "rb") as existing:
                info = os.fstat(fd)
                check(
                    stat.S_ISREG(info.st_mode)
                    and info.st_uid == os.geteuid()
                    and info.st_nlink == 1
                    and info.st_size == item["size"],
                    UNAVAILABLE,
                )
                check(transfer(existing, item["size"]) == item["sha256"], UNAVAILABLE)


def publish(store, root, files):
    written = []
    if not files:
        return written
    validate(files)
    try:
        base = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            with child_directory(base, FOLDER) as dest:
                for item in files:
                    publish_file(store, root, dest, item, written)
        finally:
            os.close(base)
        return written
    except (OSError, Problem) as error:
        discard_new(root, written)
        if isinstance(error, Problem):
            raise
        raise Problem("Crossmail couldn’t save the attachments. Check the mailbox drive and available space.") from None


def collect_unused(store, root, actions, removed=(), sweep=False):
    """Drop only Studio's own unreferenced staging copies. Never remove a delivered file."""
    directory = store.project / "files"
    if not directory.is_dir() or not safe_tree(store.project, directory):
        return
    try:
        keep = {
            f["id"]
            for item in [*store.prefs.get("drafts", {}).values(), *actions]
            if not item.get("complete")
            for f in item.get("files", [])
        }
        candidates = list(removed)
        paths = list(directory.iterdir()) if sweep else []
    except (OSError, Problem, AttributeError, TypeError, KeyError):
        # Without a complete reference set, even apparently unused files must stay.
        return
    for path in paths:
        try:
            if not ID.fullmatch(path.name) or path.is_symlink() or time.time() - path.stat().st_mtime <= 86400:
                continue
            if not any(path.glob("asset.*")):
                continue
            entry = state_file(path / "file.json")
            if entry and entry.get("id") == path.name:
                candidates.append(entry)
        except (OSError, Problem):
            continue
    for item in candidates:
        try:
            validate([item])
            if item["id"] in keep:
                continue
            manifest(store, item)
            published = Path(addresses(root, [item])[0])
            if safe_tree(root, published):
                remove_staged(store, item, keep_manifest=published.exists())
        except (OSError, Problem):
            continue
