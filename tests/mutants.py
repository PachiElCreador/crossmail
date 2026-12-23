#!/usr/bin/env python3
"""Check that the regression tests reject intentionally broken variants of the code.

Every variant runs in a throwaway directory; the working tree is never changed.
"""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

BASE = Path(__file__).resolve().parents[1]
PACKAGE = BASE / "src/crossmail"


def replace_once(module, old, new):
    """(file name, its text with one anchor replaced)."""
    source = (PACKAGE / module).read_text()
    if source.count(old) != 1:
        raise ValueError(f"mutation anchor changed in {module}; update the probe: {old.strip()[:80]}")
    return module, source.replace(old, new)


def variants():
    """(name, mutated file, its text, the test that must fail)."""
    titled = "test_cc_titled_nudge_uses_guard_and_preserves_draft"
    taskbar = "test_agy_taskbar_nudge_uses_guard_and_preserves_draft"
    pad = r'" \u00a0"'
    yield (
        "without_live_bottom_match",
        *replace_once(
            "herdr.py",
            f"        if [r.rstrip({pad}) for r in plain] != [r.rstrip({pad}) for r in rows]:\n",
            "        if False:\n",
        ),
        "test_disagreement_with_live_bottom_defers_before_prompt",
    )
    yield (
        "without_cc_titled_border_recognition",
        *replace_once("herdr.py", '(harness == "cc" and re.fullmatch(titled_border, text))', "(False)"),
        titled,
    )
    yield (
        "without_titled_outer_draft_guard",
        *replace_once(
            "herdr.py",
            "    for i in borders:\n",
            "    for i in (j for j in borders if re.fullmatch(plain_border, texts[j])):\n",
        ),
        titled,
    )
    yield (
        "without_agy_taskbar_recognition",
        *replace_once("herdr.py", '    if harness == "agy" and len(borders) >= 3:\n', "    if False:\n"),
        taskbar,
    )
    yield (
        "without_nested_draft_guard",
        *replace_once(
            "herdr.py",
            '        if glyphs and glyphs[0][0] == marker and (harness == "cc" or not glyphs[0][3]):\n',
            "        if False:\n",
        ),
        taskbar,
    )
    yield (
        "herdr_io_holds_global_lock",
        *replace_once(
            "herdr.py",
            "def herdr_call(*args, session=None):\n",
            "def herdr_call(*args, session=None):\n    from . import store\n\n    with store.locked():\n"
            "        return _herdr_call(*args, session=session)\n\n\ndef _herdr_call(*args, session=None):\n",
        ),
        "test_slow_herdr_never_blocks_mail_and_concurrent_receipt_survives",
    )
    yield (
        "composer_always_empty",
        *replace_once(
            "herdr.py",
            "def read_composer(target, harness, timeout, session=None):\n",
            'def read_composer(target, harness, timeout, session=None):\n    return "empty"\n',
        ),
        "test_busy_or_unknown_defers_without_prompt_or_leaking_draft",
    )
    yield (
        "without_final_composer_guard",
        *replace_once(
            "wake.py",
            "        input_state = herdr.read_composer(target, expected_harness, 1, session=session)\n",
            '        input_state = "empty"\n',
        ),
        "test_busy_then_empty_can_send_but_final_late_draft_cannot",
    )
    yield (
        "without_post_prompt_identity_guard",
        *replace_once(
            "wake.py",
            '            raise ValueError("Herdr reported a different recipient after prompt; inspect transport")\n',
            "            pass\n",
        ),
        "test_post_prompt_recipient_change_is_uncertain_and_persisted",
    )
    yield (
        "without_flock",
        *replace_once("store.py", "            fcntl.flock(handle, fcntl.LOCK_EX)\n", "            pass\n"),
        "test_competing_payloads_have_one_winner_even_with_slow_publication",
    )
    yield (
        "without_filename_id_guard",
        *replace_once("store.py", '        raise ValueError("message id differs from filename")\n', "        pass\n"),
        "test_filename_id_mismatch_is_reported_without_exposing_content",
    )
    yield (
        "without_recipient_guard",
        *replace_once(
            "store.py",
            '                    if data["to"] != address(addr):\n'
            '                        raise ValueError("recipient differs from mailbox")\n',
            "",
        ),
        "test_address_directory_collision_does_not_expose_other_recipient",
    )
    source = (PACKAGE / "store.py").read_text()
    begin, end = source.index("def atomic_json("), source.index("\ndef now():")
    direct = (
        "def atomic_json(path, data):\n    path.parent.mkdir(parents=True, exist_ok=True)\n"
        "    path.write_text(json.dumps(data))\n\n"
    )
    yield (
        "direct_write_instead_of_atomic_publish",
        "store.py",
        source[:begin] + direct + source[end:],
        "test_kill_during_write_never_replaces_complete_published_message",
    )


def check(variant):
    """None when the test passes on the real code and fails on the broken one; else what went wrong."""
    name, module, source, test = variant
    with tempfile.TemporaryDirectory(prefix="crossmail-mutant-") as tmp:
        package = Path(tmp) / "src/crossmail"
        shutil.copytree(PACKAGE, package, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(BASE / "tests", Path(tmp) / "tests", ignore=shutil.ignore_patterns("__pycache__"))
        env = os.environ | {"PYTHONPATH": str(package.parent), "PYTHONDONTWRITEBYTECODE": "1"}
        command = [sys.executable, "-m", "unittest", f"test_cli.MailTests.{test}"]

        def run():
            return subprocess.run(command, cwd=Path(tmp) / "tests", env=env, capture_output=True, text=True, timeout=60)

        try:
            control = run()
            if control.returncode:
                return f"{name}: the test fails without the mutation\n{control.stderr}"
            (package / module).write_text(source)
            result = run()
        except subprocess.TimeoutExpired:
            return f"{name}: timeout"
        rejected = result.returncode == 1 and "FAILED (failures=" in result.stderr and "ERROR:" not in result.stderr
        return None if rejected else f"{name}: SURVIVED\n{result.stderr}"


def main():
    every = list(variants())
    with ThreadPoolExecutor(max_workers=4) as pool:
        failures = [problem for problem in pool.map(check, every) if problem]
    print("\n".join(failures) or f"{len(every)} broken variants, all rejected")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
