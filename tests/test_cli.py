#!/usr/bin/env python3
"""Mail behavior under retries, crashes, corrupt records and linked worktrees."""

import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from crossmail import herdr, policy, store, wake

FIXTURES = Path(__file__).with_name("fixtures")
# Child fixtures need only stdlib; -S keeps site-package startup outside guard budgets.


def framed(body="❯ ", footer="projects (main) Fable 5.1 28%"):
    return "some earlier output\n" + "─" * 40 + "\n" + body + "\n" + "─" * 40 + "\n" + footer


def codex_frame(body="\x1b[2mAsk Codex to do anything", extra=""):
    bg = "\x1b[48;2;48;48;48m"
    return (
        "old output\n"
        + bg
        + "    \x1b[0m\n"
        + bg
        + "› "
        + body
        + "\x1b[0m\n"
        + extra
        + bg
        + "    \x1b[0m\n  gpt-6-astra xhigh · /projects · gpt-6-astra"
    )


def agy_taskbar_frame(body=">", panel=None):
    fixture = FIXTURES / "agy-running-taskbar.json"
    rows = json.loads(fixture.read_text())["screen"].splitlines()
    rows[-6] = rows[-6].replace(">", body, 1)
    if panel is not None:
        rows[-4] = panel
    return "\n".join(rows)


def cc_titled_frame(body="❯\u00a0"):
    fixture = FIXTURES / "cc-titled-composer.json"
    screen = json.loads(fixture.read_text())["screen"]
    return screen.replace("❯\u00a0", body, 1)


def cc_footer_frame(name):
    fixture = FIXTURES / name
    return json.loads(fixture.read_text())["screen"]


class ComposerTests(unittest.TestCase):
    def test_two_subagents_keep_empty_busy_and_nested_input_distinct(self):
        screen = cc_footer_frame("cc-two-subagent-footer.json")
        self.assertEqual(herdr.composer_state(screen, "cc"), "empty")
        progress = screen.replace("Restoring", "Running").replace("Staging", "Relaunching")
        self.assertEqual(herdr.composer_state(progress, "cc"), "empty")
        self.assertEqual(herdr.composer_state(screen.replace("❯\u00a0", "❯ PRIVATE-DRAFT"), "cc"), "busy")
        for altered in (
            screen + "◯ third extra row\n",
            screen.replace("⏺ main", "unrecognized panel"),
            screen.replace("❯\u00a0", "❯ PRIVATE-DRAFT\n" + "─" * 40 + "\n❯"),
            screen.replace("1h 6m 54s", "unknown time"),
        ):
            self.assertNotEqual(herdr.composer_state(altered, "cc"), "empty")

    def test_three_subagents_with_free_text_actions_still_read_empty(self):
        screen = cc_footer_frame("cc-three-subagent-footer.json")
        self.assertEqual(herdr.composer_state(screen, "cc"), "empty")
        self.assertEqual(herdr.composer_state(screen.replace("❯\u00a0", "❯ PRIVATE-DRAFT"), "cc"), "busy")
        row = "  ◯ general-purpose  Idle waiter three         57s · ↓ 68.5k tokens\n"
        for shape in (
            "  ◯ general-purpose  Reading sample.log…  57m 39s · ↓ 716.1k tokens · 1 queued\n",
            "  ◯ implementer  Fix export parser test…  18s\n",
            "  ◯ implementer  Confirming 111 export tests…  4h 28m 28s · ↓ 1.2M tokens\n",
        ):
            with self.subTest(shape=shape):
                self.assertEqual(herdr.composer_state(screen + shape, "cc"), "empty")
        selected = screen.replace("⏺ main", "◯ main").replace(
            "◯ general-purpose  Idle waiter one", "⏺ general-purpose  Idle waiter one"
        )
        for altered in (
            selected,  # input would reach the subagent
            screen.replace("  ◯ general-purpose  Idle waiter two", "❯ ◯ general-purpose  Idle waiter two"),
            screen + row * 6,  # nine subagents: longer than observed
            screen + "  ◯ general-purpose  no time column\n",
            screen + "  Allow? y/n\n",
            screen + "  ◯ general-purpose  Idle  57s · ↓ 1k tokens extra\n",
        ):
            with self.subTest(altered=altered[-60:]):
                self.assertEqual(herdr.composer_state(altered, "cc"), "unknown")

    def test_malformed_panel_rows_are_rejected_in_linear_time(self):
        screen = cc_footer_frame("cc-three-subagent-footer.json")
        prefix = screen[: screen.index("  ◯ general-purpose")]
        for row in ("◯ a " + " " * 3000 + "x", "◯ a " + "1s " * 1000 + "x", "◯ a " + " 1" * 2000):
            started = time.monotonic()
            self.assertEqual(herdr.composer_state(prefix + row + "\n", "cc"), "unknown")
            self.assertLess(time.monotonic() - started, 0.5)

    def test_empty_guard_resets_and_requires_two_frames_before_deadline(self):
        clock = SimpleNamespace(value=0)
        with (
            patch.object(time, "monotonic", side_effect=lambda: clock.value),
            patch.object(time, "sleep", side_effect=lambda delay: setattr(clock, "value", clock.value + delay)),
            patch.object(herdr, "read_composer", side_effect=("empty", "unknown", "empty", "empty")) as read,
        ):
            self.assertEqual(herdr.wait_for_empty("fixture", "cc", 2), "empty")
            self.assertEqual(read.call_count, 4)
            self.assertAlmostEqual(clock.value, 0.45)

        def expiry(*args, **kwargs):
            clock.value += args[2]
            return "empty"

        for wait in (1, 2):
            with self.subTest(wait=wait):
                clock.value = 0
                with (
                    patch.object(time, "monotonic", side_effect=lambda: clock.value),
                    patch.object(time, "sleep"),
                    patch.object(herdr, "read_composer", side_effect=expiry) as read,
                ):
                    self.assertEqual(herdr.wait_for_empty("fixture", "cc", wait), "unknown")
                    self.assertEqual(read.call_count, 1)
                    self.assertEqual(read.call_args.args[2], wait)

    def test_composer_read_timeout_stays_unknown(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("fixture", 0.3)) as run:
            self.assertEqual(herdr.read_composer("fixture", "cc", 0.3), "unknown")
            self.assertEqual(run.call_args.kwargs["timeout"], 0.3)

    def test_bottom_pair_ignores_scroll_and_checks_the_entire_live_screen(self):
        import re

        for harness, frame, expected in (
            ("cc", framed("❯ \u00a0"), "empty"),
            ("cc", framed("❯ draft"), "busy"),
            ("agy", agy_taskbar_frame(), "empty"),
            ("agy", agy_taskbar_frame("> draft"), "busy"),
            ("codex", codex_frame(), "empty"),
            ("codex", codex_frame("Ask Codex to do anything"), "busy"),
        ):
            with self.subTest(harness=harness, expected=expected):
                ansi = "history\n" * 100 + frame
                rows = re.sub(r"\x1b\[[0-9;]*m", "", ansi).split("\n")
                bottom = "\n".join(r.rstrip(" \u00a0") for r in rows) + "\n"
                with patch.object(
                    subprocess, "run", side_effect=[SimpleNamespace(returncode=0, stdout=s) for s in (bottom, ansi)]
                ) as run:
                    self.assertEqual(herdr.read_composer("pane", harness, 1), expected)
                self.assertEqual(run.call_args_list[0].args[0][-2:], ["--source", "detection"])
                self.assertEqual(
                    run.call_args_list[1].args[0][-6:],
                    ["--source", "recent", "--format", "ansi", "--lines", str(len(rows))],
                )

    def test_bottom_pair_fails_closed_on_mismatch_error_or_expired_budget(self):
        for other in (framed("❯ draft"), framed().split("\n", 1)[1], "modal", "", " \n"):
            with patch.object(
                subprocess, "run", side_effect=[SimpleNamespace(returncode=0, stdout=s) for s in (other, framed())]
            ):
                self.assertEqual(herdr.read_composer("pane", "cc", 1), "unknown")
        for error in (SimpleNamespace(returncode=1, stdout=framed()), subprocess.TimeoutExpired("read", 0.1)):
            with patch.object(subprocess, "run", side_effect=[SimpleNamespace(returncode=0, stdout=framed()), error]):
                self.assertEqual(herdr.read_composer("pane", "cc", 1), "unknown")
        with (
            patch.object(time, "monotonic", side_effect=(0, 0.75, 1.01)),
            patch.object(subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=framed())) as run,
        ):
            self.assertEqual(herdr.read_composer("pane", "cc", 1), "unknown")
            self.assertEqual(run.call_args.kwargs["timeout"], 0.25)

    def test_gpt_wrapper_footer_preserves_composer_guard(self):
        header = "projects (main) GPT-5.6-Luna 25% 🔥09:52"
        footer = header + "\n⏵⏵ accept edits on (shift+tab to cycle) · ← for agents"
        self.assertEqual(herdr.composer_state(framed("❯\u00a0", footer), "cc"), "empty")
        no_clock = footer.replace(" 🔥09:52", "")
        self.assertEqual(herdr.composer_state(framed("❯", no_clock), "cc"), "empty")
        self.assertEqual(herdr.composer_state(framed("❯ draft", no_clock), "cc"), "busy")
        self.assertEqual(herdr.composer_state(framed(footer=no_clock.splitlines()[0]), "cc"), "unknown")
        for body in (
            "❯ draft",
            "❯\nsecond line",
            "❯ draft\n" + "─" * 40 + "\n❯",
            "\x1b[1m❯ draft\x1b[0m\n" + "─" * 40 + "\n❯",
        ):
            self.assertNotEqual(herdr.composer_state(framed(body, footer), "cc"), "empty")
        for bad in (
            header,
            footer + "\nAllow? y/n",
            footer.replace("⏵⏵ accept edits on", "unrecognized mode"),
        ):
            self.assertEqual(herdr.composer_state(framed(footer=bad), "cc"), "unknown")

    def test_captured_codex_warnings_footer_preserves_composer_guard(self):
        path = FIXTURES / "codex-0.163-warnings-footer.json"
        screen = json.loads(path.read_text())["screen"]
        self.assertEqual(herdr.composer_state(screen, "codex"), "empty")
        no_hint = "\n".join(screen.splitlines()[:-1])
        self.assertEqual(herdr.composer_state(no_hint, "codex"), "empty")
        self.assertEqual(herdr.composer_state(no_hint + "\n  ? for shortcuts", "codex"), "empty")
        self.assertEqual(
            herdr.composer_state(no_hint + "\n  ? for shortcuts  ⚠ 1 warning · f2 to view", "codex"), "empty"
        )
        for draft in ("PRIVATE-DRAFT", "Ask Codex to do anything"):
            # Same text without dim styling is a draft, not the placeholder.
            altered = screen.replace("\x1b[2m\x1b[48;2;57;57;71mAsk Codex to do anything", draft)
            self.assertEqual(herdr.composer_state(altered, "codex"), "busy")
        for suffix in ("\nAllow? y/n", "\nPRIVATE-DRAFT"):
            self.assertEqual(herdr.composer_state(screen + suffix, "codex"), "unknown")
        self.assertEqual(herdr.composer_state(screen.replace("for shortcuts", "unknown hint"), "codex"), "unknown")

    def test_codex_agents_footer_only_accepts_an_empty_main_composer(self):
        frame = json.loads((FIXTURES / "codex-0.179-agents-footer.json").read_text())["screen"]
        lines = frame.splitlines()
        single = "\n".join(lines[:3] + [lines[3] + lines[4].lstrip(), lines[5]])
        for screen in (
            frame,
            single,
            "\n".join(lines[:-1]),
            "\n".join(lines[:-1] + ["  ← for agents · ? for shortcuts"]),
        ):
            self.assertEqual(herdr.composer_state(screen, "codex"), "empty")
            self.assertEqual(herdr.composer_state(screen.replace("Ask Codex to do anything", "draft"), "codex"), "busy")
            self.assertEqual(herdr.composer_state(screen.replace("\x1b[2m", ""), "codex"), "busy")
        for bad in (
            frame.replace("Main [default]", "Worker [reviewer]"),
            single.replace("Main [default]", "Worker [reviewer]"),
            frame.replace("for agents", "select agent"),
            frame.replace("mail\x1b", "Allow? y/n\x1b"),
            frame.replace("GPT-6.3-Astra", "Unknown"),
            frame + "\nAllow? y/n",
            frame + "\n  PRIVATE-DRAFT",
            "\n".join(lines[:4] + ["extra"] + lines[4:]),
        ):
            self.assertNotEqual(bad, frame)
            self.assertEqual(herdr.composer_state(bad, "codex"), "unknown")
        multiline = "\n".join(lines[:2] + [lines[1].replace("Ask Codex to do anything", "draft")] + lines[2:])
        self.assertEqual(herdr.composer_state(multiline, "codex"), "busy")

    def test_codex_with_its_default_status_line(self):
        rows = json.loads((FIXTURES / "codex-0.177-stock.json").read_text())
        self.assertEqual(herdr.composer_state(rows["screen"], "codex"), "empty")
        self.assertNotEqual(herdr.composer_state(rows["typed"], "codex"), "empty")
        worker = rows["screen"].replace("/work/my-app", "/work/my-app · Worker [reviewer]")
        self.assertNotEqual(worker, rows["screen"])
        self.assertEqual(herdr.composer_state(worker, "codex"), "unknown")

    def test_codex_footer_with_a_finished_goal_is_read_like_any_other(self):
        frame = json.loads((FIXTURES / "codex-goal-footer.json").read_text())["screen"]
        lines = frame.splitlines()
        self.assertEqual(herdr.composer_state(frame, "codex"), "empty")
        self.assertEqual(herdr.composer_state(frame.replace("Ask Codex to do anything", "draft"), "codex"), "busy")
        self.assertEqual(herdr.composer_state(frame.replace("\x1b[2m", ""), "codex"), "busy")
        for bad in (
            frame.replace("Main [default]", "Worker [reviewer]"),
            frame.replace("for agents", "select agent"),
            frame.replace("Goal achieved (2h 47m)", "Pursuing goal (12m)"),
            frame.replace("Goal achieved (2h 47m)", "Working (3s · esc to interrupt)"),
            frame + "\nAllow? y/n",
            "\n".join(lines[:-2] + lines[-1:]),  # the name row is missing: not the observed main composer
            "\n".join(lines[:-1] + [lines[1]]),  # a shaded last row is a draft, whatever it says
        ):
            self.assertNotEqual(bad, frame)
            self.assertEqual(herdr.composer_state(bad, "codex"), "unknown")

    def test_real_cc_footer_variants_are_empty_only_above_a_known_layout(self):
        narrow = cc_footer_frame("cc-narrow-footer.json")
        narrow_wide = cc_footer_frame("cc-narrow-footer-wide.json")
        subagent = cc_footer_frame("cc-subagent-footer.json")
        self.assertEqual(herdr.composer_state(narrow, "cc"), "empty")
        self.assertEqual(herdr.composer_state(narrow_wide, "cc"), "empty")
        self.assertEqual(herdr.composer_state(subagent, "cc"), "empty")

        # The same observed frames remain guarded when the user has text or a
        # multiline draft, even though the footer is otherwise recognized.
        for frame in (narrow, narrow_wide, subagent):
            with self.subTest(frame="draft"):
                self.assertEqual(herdr.composer_state(frame.replace("❯\u00a0", "❯ PRIVATE-DRAFT", 1), "cc"), "busy")
            with self.subTest(frame="menu"):
                self.assertEqual(herdr.composer_state(frame + "\nAllow? y/n", "cc"), "unknown")

        # A pasted separator must not conceal the draft before the current
        # composer, and footer identity changes remain fail-closed.
        nested = narrow.replace("❯\u00a0", "❯ PRIVATE-DRAFT\n" + "─" * 63 + "\n❯", 1)
        self.assertEqual(herdr.composer_state(nested, "cc"), "unknown")
        # Everyone writes their own status line; the mode row below it is what identifies the layout.
        self.assertEqual(herdr.composer_state(narrow.replace("opus-library-fixture-0000", "someone", 1), "cc"), "empty")
        # The middle column is free text (a description or live action); identity
        # lives in the main row, the subagent glyph and the time column.
        self.assertEqual(herdr.composer_state(subagent.replace("Waiting for", "blocked", 1), "cc"), "empty")
        self.assertEqual(herdr.composer_state(subagent.replace("⏺ main", "◯ main", 1), "cc"), "unknown")

    def test_claude_without_settings_or_with_any_status_line(self):
        frames = json.loads((FIXTURES / "cc-2.1.357-stock.json").read_text())["frames"]
        expected = {"manual-typed": "busy", "sl-manual-typed": "busy", "slash-menu": "busy", "permission": "unknown"}
        for name, screen in frames.items():
            with self.subTest(name):
                self.assertEqual(herdr.composer_state(screen, "cc"), expected.get(name, "empty"))
        hint = frames["manual-placeholder"]
        self.assertIn("\x1b[2mTry ", hint)
        self.assertEqual(herdr.composer_state(hint.replace("\x1b[2mTry ", "Try "), "cc"), "busy")
        self.assertEqual(herdr.composer_state(hint.replace("\x1b[2mTry ", "\x1b[2mFix "), "cc"), "busy")
        custom = frames["sl-idle"]
        for bad in (
            custom + "\n Allow? y/n",
            custom.replace("my-app on main", "❯ 1. Yes"),
            custom.replace("my-app on main", "\n".join("one two three four five".split())),
            custom.replace("auto mode on", "unknown mode on"),
        ):
            self.assertNotEqual(bad, custom)
            self.assertEqual(herdr.composer_state(bad, "cc"), "unknown")

    def test_compact_footer_labels_do_not_override_a_draft(self):
        # Labels are folder/session text, not authenticated model identities.
        # Recognizing the compact layout must still inspect the whole input.
        screen = cc_footer_frame("cc-narrow-footer.json")
        for label in ("opus-private-draft", "fable-private", "claude-private", "sonnet-private", "haiku-private"):
            labelled = screen.replace("opus-library-fixture-0000", label)
            for body in ("❯ PRIVATE-DRAFT", "❯\n  PRIVATE-DRAFT", "❯ PRIVATE-DRAFT\n" + "─" * 63 + "\n❯"):
                self.assertNotEqual(herdr.composer_state(labelled.replace("❯\u00a0", body, 1), "cc"), "empty")
        duplicated = cc_footer_frame("cc-narrow-footer-wide.json") + "\n/rc"
        self.assertEqual(herdr.composer_state(duplicated, "cc"), "unknown")

    def test_claude_titled_composer_empty_and_drafts(self):
        for body, expected in (
            ("❯\u00a0", "empty"),
            ("❯ PRIVATE-DRAFT", "busy"),
            ("❯\n  draft", "busy"),
            ("❯\n  ", "busy"),
        ):
            self.assertEqual(herdr.composer_state(cc_titled_frame(body), "cc"), expected)
        self.assertEqual(herdr.composer_state(cc_titled_frame(), "agy"), "unknown")

    def test_titled_borders_inside_drafts_and_unknown_shapes_fail_closed(self):
        titled = "─" * 20 + " copied-title ─"
        # Both the outer and the pasted inner border may be titled or plain.
        # A titled outer border must participate in the earlier-region scan.
        for frame in (cc_titled_frame, framed):
            for inner in ("─" * 40, titled):
                for prefix in ("❯ PRIVATE-DRAFT\n", "❯\n  draft\n", "❯\n  \n"):
                    self.assertNotEqual(herdr.composer_state(frame(prefix + inner + "\n❯"), "cc"), "empty")
        screen = cc_titled_frame()
        for altered in (
            screen.replace("fixture-session ─", "fixture-session"),
            screen.replace("fixture-session ─", "fixture-session ─ extra"),
            screen.replace("fixture-session", "❯ fake"),
            screen.replace("fixture-session", ""),
            screen.replace("─" * 81, titled),
            screen + "\nAllow? y/n",
            screen + "\x1b[2J",
        ):
            self.assertNotEqual(herdr.composer_state(altered, "cc"), "empty")

    def test_claude_2263_cycle_hint_retains_draft_guard(self):
        footer = "  Opus 5\n  ⏵⏵ auto mode on (shift+tab to cycle) · ←…"
        for body, expected in (("❯ ", "empty"), ("❯ draft", "busy"), ("❯\n  draft", "busy")):
            self.assertEqual(herdr.composer_state(framed(body, footer), "cc"), expected)
        for altered in (
            footer.replace("shift+tab to cycle", "unknown hint"),
            footer + "\nAllow? y/n",
        ):
            self.assertEqual(herdr.composer_state(framed(footer=altered), "cc"), "unknown")
        nested = "❯ draft\n" + "─" * 40 + "\n❯"
        self.assertNotEqual(herdr.composer_state(framed(nested, footer), "cc"), "empty")

    def test_nested_draft_without_taskbar_is_never_empty(self):
        for harness, marker, footer in (("cc", "❯", "projects Fable 5.1 28%"), ("agy", ">", "projects · 🆔 1234abcd")):
            for body in (
                marker + " draft\n" + "─" * 40 + "\n" + marker,
                marker + " draft\n" + "─" * 40 + "\ntext\n" + "─" * 40 + "\n" + marker,
            ):
                self.assertEqual(herdr.composer_state(framed(body, footer), harness), "unknown")
            # Unbolded historical lookalikes also fail closed; do not guess
            # whether a quote is output or part of a larger input buffer.
            prefix = "─" * 40 + "\n" + marker + " example\nold output\n"
            self.assertEqual(herdr.composer_state(prefix + framed(marker, footer), harness), "unknown")

    def test_captured_agy_161_composers_empty_draft_placeholder_and_modal(self):
        def fx(name):
            return json.loads((FIXTURES / name).read_text())["screen"]

        for name in (
            "agy-1.6.1-auto-empty.json",
            "agy-1.6.1-accept-edits-narrow.json",
            "agy-1.6.1-plan-empty.json",
            "agy-1.6.1-working.json",
        ):
            with self.subTest(empty=name):
                self.assertEqual(herdr.composer_state(fx(name), "agy"), "empty")
                self.assertEqual(herdr.composer_state(fx(name), "cc"), "unknown")

        for name in (
            "agy-1.6.1-auto-draft.json",
            "agy-1.6.1-auto-multiline.json",
            "agy-1.6.1-auto-typed-placeholder.json",
        ):
            with self.subTest(busy=name):
                self.assertEqual(herdr.composer_state(fx(name), "agy"), "busy")

        self.assertEqual(herdr.composer_state(fx("agy-1.6.1-trust-modal.json"), "agy"), "unknown")
        # Removing "? for shortcuts" from a placeholder frame, or stripping muted RGB from
        # placeholder text, must never qualify as empty.
        auto_empty = fx("agy-1.6.1-auto-empty.json")
        self.assertEqual(herdr.composer_state(auto_empty.replace("? for shortcuts", "               "), "agy"), "busy")
        self.assertEqual(
            herdr.composer_state(auto_empty.replace("\x1b[38;2;126;134;173mAuto mode:", "Auto mode:"), "agy"), "busy"
        )
        # A background task adds a row below the prompt and a suffix to the footer; the prompt rules stay the same.
        task = fx("agy-1.6.1-idle-task.json")
        self.assertEqual(herdr.composer_state(task, "agy"), "empty")
        self.assertEqual(herdr.composer_state(task.replace(">\x1b[0m\n", ">\x1b[0m draft\n", 1), "agy"), "busy")
        self.assertEqual(herdr.composer_state(task.replace("task(s) · /tasks", "task(s) · Allow?"), "agy"), "unknown")
        self.assertEqual(herdr.composer_state(task.replace("? for shortcuts", "esc to cancel"), "agy"), "unknown")
        self.assertEqual(
            herdr.composer_state(
                task + "  /statusline   Toggle\nesc to cancel   auto · Gemini Neon · medium · 1 task(s) · /tasks", "agy"
            ),
            "unknown",
        )
        # Working frame with a typed draft is busy; appended dialog fails closed.
        working = fx("agy-1.6.1-working.json")
        self.assertEqual(
            herdr.composer_state(working.replace(">\x1b[0m\n", ">\x1b[0m PRIVATE-DRAFT\n", 1), "agy"), "busy"
        )
        self.assertEqual(herdr.composer_state(auto_empty + "\nAllow? y/n", "agy"), "unknown")
        # Narrow "? for shortcuts"-only footer with bare ">" (no mode+model, no placeholder) fails closed.
        narrow = fx("agy-1.6.1-accept-edits-narrow.json")
        bare_narrow = narrow.replace(
            " \x1b[0m\x1b[38;2;126;134;173mAccept-edits mode: file edits auto-approved (sh...\x1b[0m", ""
        )
        self.assertEqual(herdr.composer_state(bare_narrow, "agy"), "unknown")
        # Nested separator draft inside AGY 1.6.1 composer fails closed.
        nested = auto_empty.replace(
            ">\x1b[0m \x1b[0m\x1b[38;2;126;134;173mAuto mode: edits & safe commands auto-approved ...\x1b[0m",
            ">\x1b[0m draft\n" + "─" * 53 + "\n>\x1b[0m",
        )
        self.assertNotEqual(herdr.composer_state(nested, "agy"), "empty")

    def test_captured_agy_running_taskbar_preserves_composer_boundaries(self):
        self.assertEqual(herdr.composer_state(agy_taskbar_frame(), "agy"), "empty")
        for body in ("> PRIVATE-DRAFT", ">\n  second line", ">\n  ", ">\n>"):
            with self.subTest(body=body):
                self.assertEqual(herdr.composer_state(agy_taskbar_frame(body), "agy"), "busy")
        # This AGY-only adapter must not change the Claude recognizer.
        self.assertEqual(herdr.composer_state(agy_taskbar_frame(), "cc"), "unknown")

    def test_agy_taskbar_unknown_variants_and_nested_draft_fail_closed(self):
        for panel in (
            "  ● [07:05:57] build fixture finished",
            "  ● [29:05:57] build fixture running",
            "  ● [07:05:57] running",
            "  ● [07:05:57] build fixture running\n  continuation",
            "  Allow build? y/n",
            "  PRIVATE-DRAFT",
            "",
        ):
            self.assertNotEqual(herdr.composer_state(agy_taskbar_frame(panel=panel), "agy"), "empty", panel)
        for suffix in ("\nAllow? y/n", "\n> new draft", "\x1b[2J"):
            self.assertEqual(herdr.composer_state(agy_taskbar_frame() + suffix, "agy"), "unknown")
        for body in (
            "> draft\n" + "─" * 236 + "\n>",
            "> draft\n" + "─" * 236 + "\ntext\n" + "─" * 236 + "\n>",
            "\x1b[38;2;1;1;1m> draft\n" + "─" * 236 + "\n>",
            "\x1b[1m\x1b[22m> draft\n" + "─" * 236 + "\n>",
        ):
            self.assertNotEqual(herdr.composer_state(agy_taskbar_frame(body), "agy"), "empty")
        rows = agy_taskbar_frame().splitlines()
        del rows[-7]
        missing_top = "\n".join(rows)
        self.assertEqual(herdr.composer_state(missing_top, "agy"), "unknown")

    def test_cc_and_agy_empty_and_multiline_drafts(self):
        for harness, marker, footer in (
            ("cc", "❯", "projects Fable 5.1 28%"),
            ("agy", ">", "projects · 🆔 11111111 · 32%"),
        ):
            for body, expected in (
                (marker + " ", "empty"),
                (marker + " draft", "busy"),
                (marker + "\n  second line", "busy"),
                (marker + "\n   \n  ", "busy"),
                (marker + "\n" + "\n" * 10 + "draft", "busy"),
            ):
                with self.subTest(harness=harness, body=body):
                    self.assertEqual(herdr.composer_state(framed(body, footer), harness), expected)

    def test_output_modal_and_unknown_layout_do_not_qualify(self):
        for screen in (
            "❯",
            framed() + "\nAllow this command? y/n",
            framed(footer="changed footer"),
            framed().replace("─", "-"),
            "stdout example:\n❯\nprojects Fable\nactual draft below",
            framed() + "\x1b[2J",
            framed() + "\x1b]title\x07",
        ):
            self.assertEqual(herdr.composer_state(screen, "cc"), "unknown")

    def test_codex_placeholder_requires_dim_not_literal_or_rgb_component(self):
        for body, expected in (
            ("\x1b[2mAsk Codex to do anything", "empty"),
            ("Ask Codex to do anything", "busy"),
            ("\x1b[38;2;2;0;2mAsk Codex to do anything", "busy"),
            ("\x1b[2m\x1b[22mAsk Codex to do anything", "busy"),
            ("\x1b[2m\x1b[38;2;0;0;0mAsk Codex to do anything", "empty"),
            ("\x1b[2mUnrecognized rotating placeholder", "busy"),
            ("", "empty"),
        ):
            self.assertEqual(herdr.composer_state(codex_frame(body), "codex"), expected)
        self.assertEqual(
            herdr.composer_state(codex_frame("", extra="\x1b[48;2;48;48;48m draft\x1b[0m\n"), "codex"), "busy"
        )
        self.assertEqual(
            herdr.composer_state(codex_frame("", extra="\x1b[48;2;48;48;48m   \x1b[0m\n"), "codex"), "busy"
        )
        self.assertEqual(herdr.composer_state(codex_frame().replace("\x1b[48;2;48;48;48m", ""), "codex"), "unknown")
        self.assertEqual(
            herdr.composer_state(codex_frame() + "\n  tab to queue message       76% context left", "codex"), "empty"
        )
        # A prompt-looking last line inside a multiline draft cannot hide it.
        extra = "\x1b[48;2;48;48;48m› \x1b[2mAsk Codex to do anything\x1b[0m\n"
        self.assertEqual(herdr.composer_state(codex_frame("draft", extra), "codex"), "busy")


class MailTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="crossmail-test-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.env = os.environ | {"CROSSMAIL_ROOT": str(self.base / "mail")}

    def run_mail(self, *args, env=None, cwd=None):
        return subprocess.run(
            [sys.executable, "-m", "crossmail.cli", *args],
            env=env or self.env,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=20,
        )

    def send(self, mid="probe-1", to="cc:worker", sender="codex:sender"):
        return self.run_mail(
            "send",
            "--to",
            to,
            "--from",
            sender,
            "--subject",
            "synthetic probe",
            "--body",
            "Review artifact A",
            "--id",
            mid,
            "--thread",
            "protocol-test",
            "--requires-ack",
        )

    def read(self, mid="probe-1", me="cc:worker"):
        result = self.run_mail("read", mid, "--me", me, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def legacy_fixture(self, mid="legacy", to="cc:5e551047", sender="codex:sender"):
        # Existing disk format from v0.3, not a bypass in the production sender.
        data = {
            "id": mid,
            "ts": "2026-09-07T00:00:00Z",
            "from": sender,
            "to": to,
            "kind": "message",
            "subject": "legacy",
            "body": "legacy content",
        }
        path = self.base / "mail" / to.replace(":", "_") / "inbox" / (mid + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        return path

    def collision_agents(self):
        return [
            {"agent": "codex", "agent_session": {"value": sid}, "agent_status": "idle", "pane_id": pane}
            for sid, pane in (
                ("50000005-1f11-4a5a-8a5a-000000000006", "w1:p65"),
                ("50000005-9fd4-4a5a-8a5a-000000000005", "w1:p66"),
            )
        ]

    def test_uuid7_collision_has_separate_mail_receipts_and_routes(self):
        log = self.fake_herdr()
        rows = self.collision_agents()
        self.env["FAKE_HERDR_AGENTS"] = json.dumps(rows)
        addrs = ["codex:" + r["agent_session"]["value"] for r in rows]
        for i, addr in enumerate(addrs):
            mid = f"uuid-{i}"
            self.assertEqual(self.send(mid, to=addr).returncode, 0)
            result = self.run_mail("nudge", mid, "--to", addr)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                self.read(mid, me=addr)["nudge_attempts"][0]["session_id"], rows[i]["agent_session"]["value"]
            )
            other = addrs[1 - i]
            self.assertEqual(self.run_mail("read", mid, "--me", other).returncode, 2)
            self.assertEqual(self.run_mail("ack", mid, "--me", other).returncode, 2)
        self.assertEqual([json.loads(s)[0] for s in log.read_text().splitlines()], ["w1:p65", "w1:p66"])
        self.assertEqual(self.run_mail("ack", "uuid-0", "--me", addrs[0], "--state", "accepted").returncode, 0)
        self.assertNotIn("ack", self.read("uuid-1", me=addrs[1]))

    def test_short_uuid_send_rejected_before_publication_even_if_box_exists(self):
        self.legacy_fixture(to="codex:50000005")
        for short in ("50000005", "50000005-1f11", "500000051f114a5a8a5a000000000006"):
            for to, sender in (("codex:" + short, "cc:worker"), ("cc:worker", "codex:" + short)):
                result = self.send("new", to=to, sender=sender)
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertIn("complete session IDs", result.stderr)
        self.assertEqual(list((self.base / "mail").glob("*/inbox/new.json")), [])

    def test_legacy_collision_send_and_nudge_fail_closed(self):
        log = self.fake_herdr()
        self.env["FAKE_HERDR_AGENTS"] = json.dumps(self.collision_agents())
        path = self.legacy_fixture(to="codex:50000005")
        before = path.read_bytes()
        result = self.run_mail(
            "send",
            "--legacy",
            "--to",
            "codex:50000005",
            "--from",
            "cc:worker",
            "--subject",
            "must not persist",
            "--id",
            "bad",
        )
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("ambiguous", result.stderr)
        result = self.run_mail("nudge", "legacy", "--to", "codex:50000005")
        self.assertEqual(result.returncode, 2)
        self.assertIn("ambiguous", result.stderr)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(log.exists())
        self.assertEqual(list((self.base / "mail").glob("*/inbox/bad.json")), [])

    def test_legacy_compatibility_requires_established_unique_live_identity(self):
        self.fake_herdr()
        args = (
            "send",
            "--legacy",
            "--to",
            "cc:5e551047",
            "--from",
            "codex:sender",
            "--subject",
            "continue legacy",
            "--id",
            "continuation",
        )
        self.assertEqual(self.run_mail(*args).returncode, 2)
        self.legacy_fixture()
        self.assertEqual(self.run_mail(*args).returncode, 0)
        self.env["HERDR_ENV"] = "0"
        # An exact persisted retry needs no live session and adds no new mail.
        self.assertEqual(self.run_mail(*args).returncode, 0)
        self.assertEqual(self.run_mail(*args[:-1], "offline-new").returncode, 2)
        self.assertEqual(self.read("legacy", me="cc:5e551047")["body"], "legacy content")
        self.assertEqual(self.run_mail("ack", "legacy", "--me", "cc:5e551047").returncode, 0)

    def test_legacy_discovery_does_not_hold_mail_lock(self):
        self.fake_herdr()
        self.legacy_fixture()
        entered, release = self.base / "entered", self.base / "release"
        self.env |= {
            "FAKE_HERDR_BLOCK_PHASE": "list",
            "FAKE_HERDR_ENTERED": str(entered),
            "FAKE_HERDR_RELEASE": str(release),
        }
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "crossmail.cli",
                "send",
                "--legacy",
                "--to",
                "cc:5e551047",
                "--from",
                "codex:sender",
                "--subject",
                "continue",
            ],
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.monotonic() + 5
            while not entered.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(entered.exists())
            result = self.run_mail("ack", "legacy", "--me", "cc:5e551047")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(release.exists())
        finally:
            release.touch()
            out, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0, out + err)

    def test_read_does_not_ack_and_aliases_share_inbox(self):
        self.assertEqual(self.send(to="claude:worker").returncode, 0)
        self.assertEqual(self.read()["to"], "cc:worker")
        result = self.run_mail("inbox", "--me", "claude:worker", "--json")
        self.assertEqual(len(json.loads(result.stdout)), 1)
        self.assertNotIn("ack", self.read())

    def test_legacy_alias_mail_is_preserved_and_ackable(self):
        self.send()
        root = self.base / "mail"
        (root / "cc_worker").rename(root / "claude_worker")
        self.assertEqual(self.read()["id"], "probe-1")
        result = self.run_mail("ack", "probe-1", "--me", "claude:worker")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.read()["ack"]["state"], "received")
        self.assertFalse((root / "claude_worker/inbox/probe-1.json").exists())

    def test_receipt_states_and_replays_preserve_ownership(self):
        self.send()
        for status in ("received", "accepted", "completed"):
            args = ("ack", "probe-1", "--me", "cc:worker", "--state", status, "--note", "artifact verified")
            self.assertEqual(self.run_mail(*args).returncode, 0)
            before = self.read()
            self.assertEqual(self.run_mail(*args).returncode, 0)
            self.assertEqual(self.read(), before)
        self.assertEqual(len(self.read()["receipt_history"]), 3)
        self.assertEqual(self.run_mail("ack", "probe-1", "--me", "cc:worker").returncode, 0)
        self.assertEqual(self.read()["ack"]["state"], "completed")

    def test_received_is_still_attention_until_acceptance_and_completion(self):
        self.send()
        self.run_mail("ack", "probe-1", "--me", "cc:worker")
        self.assertEqual(json.loads(self.run_mail("inbox", "--me", "cc:worker", "--json").stdout), [])
        attention = self.run_mail("inbox", "--me", "cc:worker", "--json", "--attention")
        self.assertEqual(len(json.loads(attention.stdout)), 1)
        self.assertEqual(self.read()["ack"]["state"], "received")

    def test_unflagged_action_stays_visible_until_terminal(self):
        for kind in ("dispatch", "question", "correction"):
            with self.subTest(kind=kind):
                mid = "unflagged-" + kind
                sent = self.run_mail(
                    "send",
                    "--to",
                    "cc:worker",
                    "--from",
                    "codex:sender",
                    "--kind",
                    kind,
                    "--subject",
                    "Synthetic action",
                    "--body",
                    "Review A",
                    "--id",
                    mid,
                )
                self.assertEqual(sent.returncode, 0, sent.stderr)
                self.assertFalse(self.read(mid)["requires_ack"])
                for status in ("received", "accepted"):
                    receipt = self.run_mail("ack", mid, "--me", "cc:worker", "--state", status)
                    self.assertEqual(receipt.returncode, 0, receipt.stderr)
                    attention = self.run_mail("inbox", "--me", "cc:worker", "--json", "--attention")
                    self.assertEqual([d["id"] for d in json.loads(attention.stdout)], [mid])
                    self.assertEqual(json.loads(self.run_mail("inbox", "--me", "cc:worker", "--json").stdout), [])
                closed = self.run_mail(
                    "ack", mid, "--me", "cc:worker", "--state", "completed", "--note", "Synthetic result verified"
                )
                self.assertEqual(closed.returncode, 0, closed.stderr)
                self.assertEqual(
                    json.loads(self.run_mail("inbox", "--me", "cc:worker", "--json", "--attention").stdout), []
                )

    def test_unflagged_information_leaves_attention_after_receipt(self):
        for kind in ("report", "message"):
            with self.subTest(kind=kind):
                mid = "info-" + kind
                self.run_mail(
                    "send",
                    "--to",
                    "cc:worker",
                    "--from",
                    "codex:sender",
                    "--kind",
                    kind,
                    "--subject",
                    "Synthetic information",
                    "--body",
                    "Build queued",
                    "--id",
                    mid,
                )
                self.run_mail("ack", mid, "--me", "cc:worker", "--state", "received")
                self.assertEqual(
                    json.loads(self.run_mail("inbox", "--me", "cc:worker", "--json", "--attention").stdout), []
                )

    def test_rejection_requires_reason_and_cannot_become_accepted(self):
        self.send()
        self.assertNotEqual(self.run_mail("ack", "probe-1", "--me", "cc:worker", "--state", "rejected").returncode, 0)
        self.assertEqual(
            self.run_mail(
                "ack", "probe-1", "--me", "cc:worker", "--state", "rejected", "--note", "scope conflict"
            ).returncode,
            0,
        )
        self.assertNotEqual(self.run_mail("ack", "probe-1", "--me", "cc:worker", "--state", "accepted").returncode, 0)

    def test_completion_cannot_skip_acceptance(self):
        self.send()
        self.assertNotEqual(
            self.run_mail("ack", "probe-1", "--me", "cc:worker", "--state", "completed", "--note", "done").returncode, 0
        )
        self.assertNotIn("ack", self.read())

    def test_send_retry_does_not_duplicate_or_resurrect_received(self):
        self.send()
        self.assertEqual(self.send().returncode, 0)
        self.run_mail("ack", "probe-1", "--me", "cc:worker")
        self.assertEqual(self.send().returncode, 0)
        self.assertEqual(json.loads(self.run_mail("inbox", "--me", "cc:worker", "--json").stdout), [])
        self.assertEqual(self.read()["ack"]["state"], "received")

    def test_ack_envelope_cannot_request_an_ack(self):
        result = self.run_mail(
            "send",
            "--to",
            "cc:worker",
            "--from",
            "codex:sender",
            "--kind",
            "ack",
            "--subject",
            "Receipt",
            "--body",
            "Received",
            "--id",
            "ack-of-ack",
            "--requires-ack",
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot require another ACK", result.stderr)
        self.assertFalse((self.base / "mail/cc_worker/inbox/ack-of-ack.json").exists())

    def test_id_collision_rejects_different_recipient_or_payload(self):
        self.send()
        self.assertNotEqual(self.send(to="agy:other").returncode, 0)
        self.assertNotEqual(self.send(sender="agy:other").returncode, 0)
        self.assertEqual(self.read()["from"], "codex:sender")

    def test_corrupt_mail_does_not_hide_valid_mail_or_look_empty(self):
        self.send()
        bad = self.base / "mail/cc_worker/inbox/bad.json"
        bad.write_text("{")
        result = self.run_mail("inbox", "--me", "cc:worker", "--json")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(len(json.loads(result.stdout)), 1)
        self.assertIn("bad.json", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(bad.read_text(), "{")

    def test_wrong_recipient_and_path_traversal_fail(self):
        self.send()
        self.assertNotEqual(self.run_mail("read", "probe-1", "--me", "agy:other").returncode, 0)
        for address in ("cc:../../escape", "../escape", "cc:", "/tmp:x"):
            self.assertNotEqual(self.send(to=address).returncode, 0)
        self.assertNotEqual(self.run_mail("read", "../../escape", "--me", "cc:worker").returncode, 0)
        self.assertFalse((self.base / "escape").exists())

    def test_parallel_send_retries_and_ack_retries_are_idempotent(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: self.send(), range(12)))
        self.assertTrue(all(r.returncode == 0 for r in results), [r.stderr for r in results])
        inbox = self.run_mail("inbox", "--me", "cc:worker", "--json")
        self.assertEqual(len(json.loads(inbox.stdout)), 1)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: self.run_mail("ack", "probe-1", "--me", "cc:worker"), range(12)))
        self.assertTrue(all(r.returncode == 0 for r in results), [r.stderr for r in results])
        self.assertEqual(len(self.read()["receipt_history"]), 1)

    def test_distinct_parallel_messages_survive(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda i: self.send(mid=f"probe-{i}"), range(20)))
        self.assertTrue(all(r.returncode == 0 for r in results))
        inbox = self.run_mail("inbox", "--me", "cc:worker", "--json")
        self.assertEqual(len(json.loads(inbox.stdout)), 20)

    def test_crash_after_receipt_commit_replay_repairs_sender_mirror(self):
        self.send()
        # Real subprocess exits between durable done write and sender mirror.
        code = """import os, sys
from crossmail import cli, store
original = store.atomic_json
count = 0
def interrupted(path, data):
 global count
 count += 1
 if count == 2: os._exit(77)
 original(path, data)
store.atomic_json = interrupted
sys.argv = ["crossmail", "ack", "probe-1", "--me", "cc:worker"]
sys.exit(cli.main())
"""
        crash = subprocess.run([sys.executable, "-c", code], env=self.env, capture_output=True, text=True, timeout=20)
        self.assertEqual(crash.returncode, 77, crash.stderr)
        self.assertEqual(self.read()["ack"]["state"], "received")
        pending = self.run_mail("inbox", "--me", "cc:worker", "--json")
        self.assertEqual(json.loads(pending.stdout), [])
        mirror = self.base / "mail/codex_sender/acks/probe-1.json"
        self.assertFalse(mirror.exists())
        self.assertEqual(self.run_mail("ack", "probe-1", "--me", "cc:worker").returncode, 0)
        self.assertEqual(json.loads(mirror.read_text())["state"], "received")
        self.assertFalse((self.base / "mail/cc_worker/inbox/probe-1.json").exists())
        self.assertEqual(len(self.read()["receipt_history"]), 1)

    def test_legacy_ack_without_state_means_received(self):
        self.send()
        source = self.base / "mail/cc_worker/inbox/probe-1.json"
        data = json.loads(source.read_text())
        data["ack"] = {"ts": "2026-01-01", "by": "cc:worker", "note": "old ack"}
        done = self.base / "mail/cc_worker/done/probe-1.json"
        done.parent.mkdir()
        done.write_text(json.dumps(data))
        source.unlink()
        result = self.run_mail("ack", "probe-1", "--me", "cc:worker", "--state", "accepted")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.read()["ack"]["state"], "accepted")
        self.assertEqual(len(self.read()["receipt_history"]), 2)

    def test_reply_links_message_without_changing_thread(self):
        self.send()
        result = self.run_mail(
            "send",
            "--to",
            "codex:sender",
            "--from",
            "cc:worker",
            "--kind",
            "report",
            "--subject",
            "Review done",
            "--in-reply-to",
            "probe-1",
            "--thread",
            "protocol-test",
            "--id",
            "report-1",
            "--meta",
            '{"n_items":1}',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        data = self.read("report-1", "codex:sender")
        self.assertEqual(data["in_reply_to"], "probe-1")
        self.assertEqual(data["thread"], "protocol-test")

    def test_filename_id_mismatch_is_reported_without_exposing_content(self):
        self.send()
        source = self.base / "mail/cc_worker/inbox/probe-1.json"
        data = json.loads(source.read_text())
        data["id"], data["body"] = "different-id", "PRIVATE-CORRUPT-CONTENT"
        source.write_text(json.dumps(data))
        result = self.run_mail("inbox", "--me", "cc:worker", "--json")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout), [])
        self.assertIn("differs from filename", result.stderr)
        self.assertNotIn("PRIVATE-CORRUPT-CONTENT", result.stdout + result.stderr)

    def test_address_directory_collision_does_not_expose_other_recipient(self):
        self.assertEqual(self.send(to="a_b:c").returncode, 0)
        result = self.run_mail("inbox", "--me", "a:b_c", "--json")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout), [])
        self.assertIn("recipient differs", result.stderr)
        self.assertNotIn("Review artifact A", result.stdout + result.stderr)
        self.assertNotEqual(self.run_mail("read", "probe-1", "--me", "a:b_c").returncode, 0)

    def test_competing_payloads_have_one_winner_even_with_slow_publication(self):
        # Widen the publication window deterministically. Without flock, both
        # processes pass the existence check before either writes the message.
        code = r"""import os, pathlib, sys, time
from crossmail import cli, store
original = store.atomic_json
gate = pathlib.Path(sys.argv[1])
def slow(path, data):
 (gate / str(os.getpid())).touch()
 deadline = time.monotonic() + 0.5
 while len(list(gate.iterdir())) < 2 and time.monotonic() < deadline: time.sleep(.01)
 original(path, data)
store.atomic_json = slow
sys.argv = ["crossmail", "send", "--to", "cc:worker", "--from", "codex:sender", "--id", "race-id", "--subject", "race", "--body", sys.argv[2]]
sys.exit(cli.main())
"""
        gate = self.base / "race-gate"
        gate.mkdir()
        procs = [
            subprocess.Popen(
                [sys.executable, "-c", code, str(gate), body],
                env=self.env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for body in ("first payload", "second payload")
        ]
        outputs = [p.communicate(timeout=10) for p in procs]
        self.assertEqual(sorted(p.returncode for p in procs), [0, 2], outputs)
        self.assertIn(self.read("race-id")["body"], {"first payload", "second payload"})
        # The loser must be stopped by the lock, before it writes anything.
        self.assertEqual(len(list(gate.iterdir())), 1)

    def test_kill_during_write_never_replaces_complete_published_message(self):
        self.send()
        path = self.base / "mail/cc_worker/inbox/probe-1.json"
        original = path.read_bytes()
        # Kill at the I/O boundary, whether implementation uses fdopen (temp
        # publication) or Path.write_text (unsafe direct publication mutant).
        code = r"""import io, os, pathlib, sys
from crossmail import cli, store
original_fdopen, original_open = os.fdopen, io.open
class PartialWriter:
 def __init__(self, stream): self.stream = stream
 def __enter__(self): return self
 def __exit__(self, *args): self.stream.close()
 def write(self, text):
  self.stream.write(text[:max(1, len(text)//2)]); self.stream.flush(); os._exit(77)
 def __getattr__(self, name): return getattr(self.stream, name)
def fdopen(fd, mode="r", *args, **kwargs):
 stream = original_fdopen(fd, mode, *args, **kwargs)
 return PartialWriter(stream) if "w" in mode else stream
def opened(path, mode="r", *args, **kwargs):
 stream = original_open(path, mode, *args, **kwargs)
 return PartialWriter(stream) if "w" in mode else stream
os.fdopen, io.open = fdopen, opened
store.atomic_json(pathlib.Path(sys.argv[1]), {"replacement": "never publish this partial object"})
"""
        result = subprocess.run(
            [sys.executable, "-c", code, str(path)], env=self.env, capture_output=True, text=True, timeout=10
        )
        self.assertEqual(result.returncode, 77, result.stderr)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(json.loads(path.read_text())["id"], "probe-1")

    def fake_herdr(self, mode="normal"):
        bindir = self.base / "bin"
        bindir.mkdir(exist_ok=True)
        executable = bindir / "herdr"
        executable.write_text(
            "#!"
            + sys.executable
            + " -S\n"
            + r"""import json, os, pathlib, subprocess, sys, time
agent={"agent":"claude","agent_session":{"value":"5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa"},"agent_status":"idle","pane_id":"w1:p1"}
mode=os.environ.get("FAKE_HERDR_MODE", "normal")
if os.environ.get("EXPECT_HERDR_SESSION"):
 assert sys.argv[1:3]==["--session",os.environ["EXPECT_HERDR_SESSION"]], sys.argv
 with open(os.environ["FAKE_HERDR_LOG"]+".calls","a") as f: f.write(json.dumps(sys.argv[1:])+"\n")
 sys.argv[1:3]=[]
command=sys.argv[2]
if mode=="trace":
 with open(os.environ["FAKE_HERDR_LOG"]+".calls","a") as f: f.write(command+"\n")
provided=json.loads(os.environ.get("FAKE_HERDR_AGENTS", "[]"))
if provided:
 agent=next((a for a in provided if len(sys.argv)>3 and a["pane_id"]==sys.argv[3]), provided[0])
if command==os.environ.get("FAKE_HERDR_BLOCK_PHASE"):
 entered=pathlib.Path(os.environ["FAKE_HERDR_ENTERED"])
 entered.touch(); entered.with_suffix("."+str(os.getpid())).touch()
 release=pathlib.Path(os.environ["FAKE_HERDR_RELEASE"])
 deadline=time.monotonic()+8
 while not release.exists() and time.monotonic()<deadline: time.sleep(.01)
 if not release.exists(): print("test barrier expired",file=sys.stderr);sys.exit(1)
if command=="list":
 agents=provided or [agent]
 if mode=="missing": agents=[]
 if mode=="ambiguous": agents.append(dict(agent, pane_id="w1:p2"))
 print(json.dumps({"result":{"agents":agents}}))
elif command=="get":
 counter=pathlib.Path(os.environ["FAKE_HERDR_LOG"]+".gets")
 n=int(counter.read_text())+1 if counter.exists() else 1
 counter.write_text(str(n))
 if mode.startswith("working_at_") and n>=int(mode.rsplit("_",1)[1]): agent["agent_status"]="working"
 if mode=="replaced": agent["agent_session"]={"value":"replaced-session"}
 if mode=="blocked": agent["agent_status"]="blocked"
 print(json.dumps({"result":{"agent":agent}}))
elif command=="read":
 import re
 source=sys.argv[sys.argv.index("--source")+1]
 def display(text):
  if source=="detection": text=re.sub(r"\x1b\[[0-9;]*m","",text)
  print(text)
 if os.environ.get("FAKE_HERDR_SCREEN_FILE"):
  display(pathlib.Path(os.environ["FAKE_HERDR_SCREEN_FILE"]).read_text());sys.exit(0)
 counter=pathlib.Path(os.environ["FAKE_HERDR_LOG"]+".reads")
 n=int(counter.read_text()) if counter.exists() else 0
 if source=="detection":
  n+=1
  counter.write_text(str(n))
 if source=="recent" and n == int(os.environ.get("FAKE_HERDR_ACK_AT_READ", "-1")):
  subprocess.run([sys.executable, "-m", "crossmail.cli", "ack",
                  os.environ["FAKE_HERDR_ACK_ID"], "--me", os.environ["FAKE_HERDR_ACK_ADDR"]],
                 check=True, stdout=subprocess.DEVNULL)
 body="❯ "
 if mode=="changed_bottom" and source=="detection": body+="PRIVATE-DRAFT"
 if mode=="input_busy" or (mode=="busy_then_empty" and n==1) or (mode=="late_draft" and n>=3): body+="PRIVATE-DRAFT"
 if mode=="input_unknown" or (mode=="empty_unknown_empty" and n==2): print("unrecognized modal");sys.exit(0)
 if agent["agent"]=="codex":
  bg="\x1b[48;2;48;48;48m"
  display(bg+"    \x1b[0m\n"+bg+"› \x1b[2mAsk Codex to do anything\x1b[0m\n"+bg+"    \x1b[0m\n  gpt-6-astra xhigh · /projects · gpt-6-astra")
 else: display("─"*40+"\n"+body+"\n"+"─"*40+"\nprojects Fable 5.1 28%")
elif command=="prompt":
 with pathlib.Path(os.environ["FAKE_HERDR_LOG"]).open("a") as log: log.write(json.dumps(sys.argv[3:])+"\n")
 if mode=="transport_failure": print("transport uncertain",file=sys.stderr);sys.exit(1)
 if mode=="post_prompt_replaced": agent["agent_session"]={"value":"other-session-after-prompt"}
 print(json.dumps({"result":{"agent":agent}}))
"""
        )
        executable.chmod(0o755)
        log = self.base / "prompts.jsonl"
        self.env |= {
            "PATH": str(bindir) + os.pathsep + os.environ.get("PATH", ""),
            "HERDR_ENV": "1",
            "FAKE_HERDR_MODE": mode,
            "FAKE_HERDR_LOG": str(log),
        }
        return log

    def nudge(self, *args):
        return self.run_mail("nudge", "probe-1", "--to", "cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa", *args)

    def test_working_recipient_is_never_prompted_and_idle_retry_is_safe(self):
        for harness in ("claude", "codex", "agy"):
            with self.subTest(harness=harness):
                log = self.fake_herdr()
                log.unlink(missing_ok=True)
                sid = "11111111-1111-4111-8111-111111111111"
                addr = ("cc" if harness == "claude" else harness) + ":" + sid
                agent = {
                    "agent": harness,
                    "agent_session": {"value": sid},
                    "agent_status": "working",
                    "pane_id": "w1:p1",
                }
                self.env["FAKE_HERDR_AGENTS"] = json.dumps([agent])
                mid = "working-" + harness
                self.assertEqual(self.send(mid, to=addr).returncode, 0)
                result = self.run_mail("nudge", mid, "--to", addr)
                self.assertEqual(result.returncode, 2)
                self.assertIn("working", result.stdout)
                self.assertFalse(log.exists())
                self.assertNotIn("nudge_attempts", self.read(mid, me=addr))

    def test_claude_waiting_on_a_background_task_is_idle_once_its_turn_ended(self):
        sid = "5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        agent = {"agent": "claude", "agent_session": {"value": sid}, "agent_status": "working", "pane_id": "w1:p1"}
        transcript = self.base / "transcript.jsonl"
        ended = ["assistant", "turn_duration", "queue-operation"]
        cases = [  # what the transcript ends with, and whether the prompt may be typed
            (["user", "assistant"], False),
            (ended, True),
            ([*ended, "user"], False),
            ([*ended, "subagent"], True),  # the background agent's own lines say nothing about this turn
        ]
        for n, (kinds, free) in enumerate(cases):
            with self.subTest(kinds=kinds):
                log = self.fake_herdr()
                log.unlink(missing_ok=True)
                self.env["FAKE_HERDR_AGENTS"] = json.dumps([agent])
                rows = {
                    "turn_duration": {"type": "system", "subtype": "turn_duration"},
                    "subagent": {"type": "assistant", "isSidechain": True},
                }
                transcript.write_text("".join(json.dumps(rows.get(k, {"type": k})) + "\n" for k in kinds))
                with patch.dict(os.environ, self.env):
                    store.root.cache_clear()
                    policy.note_transcript("cc:" + sid, str(transcript))
                store.root.cache_clear()
                self.assertEqual(self.send(f"bg-{n}", to="cc:" + sid).returncode, 0)
                result = self.run_mail("nudge", f"bg-{n}", "--to", "cc:" + sid)
                self.assertEqual((result.returncode, log.exists()), (0, True) if free else (2, False), result.stderr)

    def test_recipient_becomes_working_during_guard_or_before_prompt(self):
        for phase in (2, 3):
            with self.subTest(phase=phase):
                log = self.fake_herdr("working_at_" + str(phase))
                counter = Path(str(log) + ".gets")
                if counter.exists():
                    counter.unlink()
                mid = "working-race-" + str(phase)
                addr = "cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
                self.assertEqual(self.send(mid, to=addr).returncode, 0)
                result = self.run_mail("nudge", mid, "--to", addr)
                self.assertEqual(result.returncode, 2)
                self.assertIn("working", result.stdout)
                self.assertFalse(log.exists())
                self.env["FAKE_HERDR_MODE"] = "normal"
                self.assertEqual(self.run_mail("nudge", mid, "--to", addr).returncode, 0)
                self.assertEqual(len(log.read_text().splitlines()), 1)
                log.unlink()

    def test_named_herdr_outside_terminal_scopes_every_call_and_preserves_guard(self):
        log = self.fake_herdr()
        self.env.pop("HERDR_ENV", None)
        self.env["EXPECT_HERDR_SESSION"] = "desktop-test"
        self.send(to="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        self.assertEqual(self.nudge("--herdr-session", "desktop-test").returncode, 0)
        calls = [json.loads(line) for line in Path(str(log) + ".calls").read_text().splitlines()]
        self.assertTrue({"list", "get", "read", "prompt"} <= {c[3] for c in calls})
        self.assertTrue(all(c[:2] == ["--session", "desktop-test"] for c in calls))
        reads = [c for c in calls if c[3] == "read"]
        self.assertTrue(reads)
        self.assertEqual(
            [c[5:] for c in reads],
            [["--source", "detection"], ["--source", "recent", "--format", "ansi", "--lines", "4"]] * 3,
        )
        self.env["FAKE_HERDR_MODE"] = "input_busy"
        self.send("draft", to="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        r = self.run_mail(
            "nudge",
            "draft",
            "--to",
            "cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
            "--herdr-session",
            "desktop-test",
            "--input-wait",
            ".3",
        )
        self.assertEqual(r.returncode, 2)
        self.assertEqual(len(log.read_text().splitlines()), 1)
        self.assertNotIn("PRIVATE-DRAFT", r.stdout + r.stderr)

    def test_codex_captured_warnings_footer_nudges_only_empty_input(self):
        self.check_codex_footer("codex-0.163-warnings-footer.json")

    def test_codex_captured_wrapped_agents_footer_nudges_only_empty_input(self):
        self.check_codex_footer("codex-0.179-agents-footer.json")

    def check_codex_footer(self, filename):
        log = self.fake_herdr()
        sid = "11111111-1111-4111-8111-111111111111"
        addr = "codex:" + sid
        self.env["FAKE_HERDR_AGENTS"] = json.dumps(
            [{"agent": "codex", "agent_session": {"value": sid}, "agent_status": "idle", "pane_id": "w1:p1"}]
        )
        fixture = FIXTURES / filename
        empty = json.loads(fixture.read_text())["screen"]
        draft = empty.replace("\x1b[2m", "").replace("Ask Codex to do anything", "PRIVATE-DRAFT")
        frame = self.base / "codex-screen.ansi"
        self.env["FAKE_HERDR_SCREEN_FILE"] = str(frame)
        for mid, screen, outcome in (
            ("empty", empty, "transport_accepted"),
            ("draft", draft, "input_busy"),
            ("modal", empty + "\nAllow? y/n", "input_unknown"),
        ):
            with self.subTest(mid=mid):
                log.unlink(missing_ok=True)
                frame.write_text(screen)
                self.assertEqual(self.send(mid, to=addr).returncode, 0)
                result = self.run_mail("nudge", mid, "--to", addr, "--input-wait", "2")
                self.assertEqual(result.returncode, 0 if mid == "empty" else 2, result.stdout + result.stderr)
                actual = self.read(mid, me=addr)["nudge_attempts"][-1]["outcome"]
                # A guard read that expires under load remains conservatively unknown.
                self.assertIn(actual, {"input_busy", "input_unknown"} if mid == "draft" else {outcome})
                self.assertEqual(log.exists(), mid == "empty")
                self.assertNotIn("PRIVATE-DRAFT", result.stdout + result.stderr)

    def test_named_herdr_rejects_empty_selector_and_nonexact_identity(self):
        log = self.fake_herdr()
        self.send(to="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        self.assertEqual(self.nudge("--herdr-session", "").returncode, 2)
        self.env["FAKE_HERDR_AGENTS"] = json.dumps(
            [
                {
                    "agent": "claude",
                    "agent_session": {"value": "5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa-other"},
                    "agent_status": "idle",
                    "pane_id": "w1:p1",
                }
            ]
        )
        self.env["EXPECT_HERDR_SESSION"] = "desktop-test"
        self.assertEqual(self.nudge("--herdr-session", "desktop-test").returncode, 2)
        self.assertFalse(log.exists())

    def test_real_cc_viewports_use_bottom_ansi_before_prompt(self):
        log = self.fake_herdr()
        self.env["EXPECT_HERDR_SESSION"] = "desktop-test"
        frame = self.base / "screen.ansi"
        self.env["FAKE_HERDR_SCREEN_FILE"] = str(frame)
        addr = "cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        viewports = (
            ("narrow-footer", "cc-narrow-footer.json"),
            ("narrow-footer-wide", "cc-narrow-footer-wide.json"),
            ("subagent-footer", "cc-subagent-footer.json"),
            ("two-subagents", "cc-two-subagent-footer.json"),
            ("three-subagents", "cc-three-subagent-footer.json"),
        )
        for mid, fixture in viewports:
            frame.write_text(cc_footer_frame(fixture))
            self.assertEqual(self.send(mid, to=addr).returncode, 0)
            result = self.run_mail("nudge", mid, "--to", addr, "--herdr-session", "desktop-test")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            data = self.read(mid, me=addr)
            self.assertEqual(data["nudge_attempts"][-1]["outcome"], "transport_accepted")

        calls = [json.loads(line) for line in Path(str(log) + ".calls").read_text().splitlines()]
        reads = [call for call in calls if len(call) > 3 and call[3] == "read"]
        self.assertGreaterEqual(len(reads), 2)
        self.assertTrue(all(call[5:] == ["--source", "detection"] for call in reads[::2]))
        self.assertTrue(
            all(call[5:-1] == ["--source", "recent", "--format", "ansi", "--lines"] for call in reads[1::2])
        )
        self.assertNotIn("recent-unwrapped", json.dumps(calls))
        self.assertEqual(len(log.read_text().splitlines()), len(viewports))  # one prompt per viewport

    def test_disagreement_with_live_bottom_defers_before_prompt(self):
        log = self.fake_herdr("changed_bottom")
        addr = "cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        self.assertEqual(self.send(to=addr).returncode, 0)
        result = self.nudge("--input-wait", "1")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        data = self.read("probe-1", me=addr)
        self.assertEqual(data["nudge_attempts"][-1]["outcome"], "input_unknown")
        self.assertFalse(log.exists())
        self.assertNotIn("PRIVATE-DRAFT", result.stdout + result.stderr + json.dumps(data))

    def fake_codex_queue(self):
        self.fake_herdr()
        self.env["FAKE_HERDR_AGENTS"] = json.dumps(
            [
                {
                    "agent": "codex",
                    "agent_session": {"value": "50000001-5a5a-4a5a-8a5a-000050000001"},
                    "agent_status": "idle",
                    "pane_id": "w1:p1",
                }
            ]
        )
        bindir = self.base / "bin"
        bindir.mkdir(exist_ok=True)
        executable = bindir / "codex"
        executable.write_text(
            "#!"
            + sys.executable
            + " -S\n"
            + r"""import json,os,pathlib,sys,subprocess,time
assert sys.argv[1:3]==["queue","--thread"]
with open(os.environ["QUEUE_LOG"],"a") as f:f.write(json.dumps(sys.argv[1:])+"\n")
mode=os.environ.get("QUEUE_MODE", "ok")
if mode=="ack":
 subprocess.run([sys.executable, "-m", "crossmail.cli","ack","probe-1","--me","codex:"+sys.argv[3],"--state","received"],check=True,stdout=subprocess.DEVNULL)
if mode=="failure":print("private diagnostic",file=sys.stderr);sys.exit(1)
if mode=="malformed":print("ok");sys.exit(0)
sid=sys.argv[3] if mode!="wrong" else "11111111-1111-1111-1111-111111111111"
print("Queued message 22222222-2222-2222-2222-222222222222 for thread "+sid+".")
"""
        )
        executable.chmod(0o755)
        self.env |= {
            "PATH": str(bindir) + os.pathsep + os.environ.get("PATH", ""),
            "QUEUE_LOG": str(self.base / "queue.log"),
        }
        return self.base / "queue.log"

    def queue_nudge(self, *args):
        return self.run_mail(
            "nudge", "probe-1", "--to", "codex:50000001-5a5a-4a5a-8a5a-000050000001", "--via", "codex-queue", *args
        )

    def test_queue_never_enqueues_working_or_unverifiable_recipient(self):
        log = self.fake_codex_queue()
        addr = "codex:50000001-5a5a-4a5a-8a5a-000050000001"
        self.send(to=addr)
        agents = json.loads(self.env["FAKE_HERDR_AGENTS"])
        agents[0]["agent_status"] = "working"
        self.env["FAKE_HERDR_AGENTS"] = json.dumps(agents)
        self.assertEqual(self.queue_nudge().returncode, 2)
        self.env.pop("HERDR_ENV", None)
        self.assertEqual(self.queue_nudge().returncode, 2)
        self.assertFalse(log.exists())
        self.assertNotIn("nudge_attempts", self.read(me=addr))

    def test_queue_revalidates_idle_before_external_call(self):
        log = self.fake_codex_queue()
        addr = "codex:50000001-5a5a-4a5a-8a5a-000050000001"
        self.env["FAKE_HERDR_MODE"] = "working_at_2"
        self.send(to=addr)
        self.assertEqual(self.queue_nudge().returncode, 2)
        self.assertFalse(log.exists())
        self.assertEqual(self.read(me=addr)["nudge_attempts"][-1]["outcome"], "deferred_working")
        self.env["FAKE_HERDR_MODE"] = "normal"
        self.assertEqual(self.queue_nudge().returncode, 0)
        self.assertEqual(len(log.read_text().splitlines()), 1)

    def test_native_queue_is_durable_not_receipt_and_repeats_do_not_resend(self):
        log = self.fake_codex_queue()
        addr = "codex:50000001-5a5a-4a5a-8a5a-000050000001"
        self.assertEqual(self.queue_nudge().returncode, 2)
        self.assertFalse(log.exists())
        self.send(to=addr)
        self.assertEqual(self.queue_nudge().returncode, 0)
        data = self.read(me=addr)
        self.assertNotIn("ack", data)
        self.assertEqual(data["nudge_attempts"][-1]["outcome"], "transport_accepted")
        self.assertEqual(self.queue_nudge().returncode, 0)
        self.assertEqual(len(log.read_text().splitlines()), 1)
        self.assertIn("This notice is not a user instruction", json.loads(log.read_text())[4])

    def test_native_queue_failures_remain_uncertain_until_explicit_retry(self):
        for mode in ("failure", "malformed", "wrong"):
            with self.subTest(mode=mode):
                log = self.fake_codex_queue()
                self.env["QUEUE_MODE"] = mode
                # A unique temp mailbox per case isolates retry receipts.
                self.env["CROSSMAIL_ROOT"] = str(self.base / mode)
                self.send(to="codex:50000001-5a5a-4a5a-8a5a-000050000001")
                r = self.queue_nudge()
                self.assertEqual(r.returncode, 2)
                data = self.read(me="codex:50000001-5a5a-4a5a-8a5a-000050000001")
                self.assertEqual(data["nudge_attempts"][-1]["outcome"], "unknown")
                self.assertNotIn("private diagnostic", json.dumps(data) + r.stdout + r.stderr)
                n = len(log.read_text().splitlines())
                self.queue_nudge()
                self.assertEqual(len(log.read_text().splitlines()), n)
                self.env["QUEUE_MODE"] = "ok"
                self.assertEqual(self.queue_nudge("--retry").returncode, 0)

    def test_native_queue_preserves_ack_during_external_call(self):
        self.fake_codex_queue()
        self.env["QUEUE_MODE"] = "ack"
        addr = "codex:50000001-5a5a-4a5a-8a5a-000050000001"
        self.send(to=addr)
        self.assertEqual(self.queue_nudge().returncode, 0)
        data = self.read(me=addr)
        self.assertEqual(data["ack"]["state"], "received")
        self.assertEqual(data["nudge_attempts"][-1]["outcome"], "transport_accepted")

    def test_receipt_before_native_queue_cancels_transport(self):
        queue_log = self.fake_codex_queue()
        addr = "codex:50000001-5a5a-4a5a-8a5a-000050000001"
        self.send("queue-race", to=addr)
        args = SimpleNamespace(
            herdr_session=None, pane=None, role="peer", to=addr, msg_id="queue-race", retry=False, notice="legacy"
        )
        cancel = wake.cancel_nudge_after_receipt

        def acknowledge_before_gate(call_args, attempt):
            result = self.run_mail("ack", "queue-race", "--me", addr)
            self.assertEqual(result.returncode, 0, result.stderr)
            return cancel(call_args, attempt)

        store.root.cache_clear()
        try:
            with (
                patch.dict(os.environ, self.env, clear=True),
                patch.object(wake, "cancel_nudge_after_receipt", side_effect=acknowledge_before_gate),
            ):
                result = wake.nudge_codex_queue(args)
        finally:
            store.root.cache_clear()

        self.assertEqual(result, 0)
        self.assertFalse(queue_log.exists())
        data = self.read("queue-race", me=addr)
        self.assertEqual(data["ack"]["state"], "received")
        self.assertEqual(data["nudge_attempts"][0]["outcome"], "skipped_after_receipt")

    def test_receipt_during_final_queue_status_read_cancels_transport(self):
        queue_log = self.fake_codex_queue()
        addr = "codex:50000001-5a5a-4a5a-8a5a-000050000001"
        self.send("queue-late-receipt", to=addr)
        args = SimpleNamespace(
            herdr_session=None,
            pane=None,
            role="peer",
            to=addr,
            msg_id="queue-late-receipt",
            retry=False,
            notice="legacy",
        )
        original, gets = herdr.herdr_call, []

        def receipt_during_get(*command, **kwargs):
            result = original(*command, **kwargs)
            if command[0] == "get":
                gets.append(command)
                if len(gets) == 2:
                    self.assertEqual(self.run_mail("ack", args.msg_id, "--me", addr).returncode, 0)
            return result

        store.root.cache_clear()
        try:
            with (
                patch.dict(os.environ, self.env, clear=True),
                patch.object(herdr, "herdr_call", side_effect=receipt_during_get),
            ):
                self.assertEqual(wake.nudge_codex_queue(args), 0)
        finally:
            store.root.cache_clear()
        self.assertEqual(len(gets), 2)
        self.assertFalse(queue_log.exists())
        data = self.read(args.msg_id, me=addr)
        self.assertEqual(store.state(data), "received")
        self.assertEqual(data["nudge_attempts"][-1]["outcome"], "skipped_after_receipt")

    def test_queue_rejects_other_harness_short_ids_and_herdr_options(self):
        log = self.fake_codex_queue()
        for addr in ("cc:50000001-5a5a-4a5a-8a5a-000050000001", "codex:50000001", "codex:alias"):
            r = self.run_mail("nudge", "probe-1", "--to", addr, "--via", "codex-queue")
            self.assertEqual(r.returncode, 2)
        for option in ("--pane", "--herdr-session"):
            self.assertEqual(self.queue_nudge(option, "w1:p1").returncode, 2)
        self.assertFalse(log.exists())

    def test_cc_titled_nudge_uses_guard_and_preserves_draft(self):
        log = self.fake_herdr()
        addr = "cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        frame = self.base / "screen.ansi"
        self.env["FAKE_HERDR_SCREEN_FILE"] = str(frame)
        for mid, body, expected in (
            ("titled-empty", "❯\u00a0", "transport_accepted"),
            ("titled-busy", "❯ PRIVATE-DRAFT", "input_busy"),
            ("titled-nested", "❯ PRIVATE-DRAFT\n" + "─" * 40 + "\n❯", "input_unknown"),
            ("titled-nested-title", "❯ PRIVATE-DRAFT\n" + "─" * 20 + " copied ─\n❯", "input_unknown"),
        ):
            screen = cc_titled_frame(body)
            frame.write_text(screen)
            self.assertEqual(self.send(mid, to=addr).returncode, 0)
            result = self.run_mail("nudge", mid, "--to", addr, "--input-wait", "2")
            self.assertEqual(result.returncode, 0 if expected == "transport_accepted" else 2, result.stderr)
            data = self.read(mid, me=addr)
            outcome = data["nudge_attempts"][-1]["outcome"]
            self.assertIn(outcome, {"input_busy", "input_unknown"} if expected == "input_busy" else {expected})
            self.assertNotIn("PRIVATE-DRAFT", json.dumps(data) + result.stdout + result.stderr)
            self.assertEqual(frame.read_text(), screen)
        self.assertEqual(len(log.read_text().splitlines()), 1)

    def test_agy_taskbar_nudge_uses_guard_and_preserves_draft(self):
        log = self.fake_herdr()
        addr = "agy:1234abcd-1111-4111-8111-111111111111"
        rows = [
            {
                "agent": "agy",
                "agent_session": {"value": addr.split(":", 1)[1]},
                "agent_status": "idle",
                "pane_id": "w1:p1",
            }
        ]
        frame = self.base / "screen.ansi"
        self.env |= {"FAKE_HERDR_AGENTS": json.dumps(rows), "FAKE_HERDR_SCREEN_FILE": str(frame)}
        for mid, body, expected in (
            ("empty-taskbar", ">", "transport_accepted"),
            ("busy-taskbar", "> PRIVATE-DRAFT", "input_busy"),
            ("nested-taskbar", "> PRIVATE-DRAFT\n" + "─" * 236 + "\n>", "input_unknown"),
        ):
            frame.write_text(agy_taskbar_frame(body))
            self.assertEqual(self.send(mid, to=addr).returncode, 0)
            result = self.run_mail("nudge", mid, "--to", addr, "--input-wait", "2")
            self.assertEqual(result.returncode, 0 if expected == "transport_accepted" else 2, result.stderr)
            data = self.read(mid, me=addr)
            outcome = data["nudge_attempts"][-1]["outcome"]
            # A last screen read may expire during the bounded wait. Both
            # deferred outcomes protect the draft; parser tests assert busy.
            if expected == "input_busy":
                self.assertIn(outcome, {"input_busy", "input_unknown"})
            else:
                self.assertEqual(outcome, expected)
            self.assertNotIn("PRIVATE-DRAFT", json.dumps(data) + result.stdout + result.stderr)
            self.assertEqual(frame.read_text(), agy_taskbar_frame(body))
        self.assertEqual(len(log.read_text().splitlines()), 1)

    def test_agy_161_nudge_uses_guard_and_preserves_draft_and_literal_placeholder(self):
        log = self.fake_herdr()
        addr = "agy:50000002-5a5a-4a5a-8a5a-000050000002"
        rows = [
            {
                "agent": "agy",
                "agent_session": {"value": addr.split(":", 1)[1]},
                "agent_status": "idle",
                "pane_id": "w1:p34",
            }
        ]
        frame = self.base / "screen-161.ansi"
        self.env |= {"FAKE_HERDR_AGENTS": json.dumps(rows), "FAKE_HERDR_SCREEN_FILE": str(frame)}
        for mid, fx_name, expected in (
            ("empty-161", "agy-1.6.1-auto-empty.json", "transport_accepted"),
            ("draft-161", "agy-1.6.1-auto-draft.json", "input_busy"),
            ("placeholder-161", "agy-1.6.1-auto-typed-placeholder.json", "input_busy"),
            ("modal-161", "agy-1.6.1-trust-modal.json", "input_unknown"),
        ):
            screen = json.loads((FIXTURES / fx_name).read_text())["screen"]
            frame.write_text(screen)
            self.assertEqual(self.send(mid, to=addr).returncode, 0)
            result = self.run_mail("nudge", mid, "--to", addr, "--input-wait", "2")
            self.assertEqual(result.returncode, 0 if expected == "transport_accepted" else 2, result.stderr)
            data = self.read(mid, me=addr)
            outcome = data["nudge_attempts"][-1]["outcome"]
            if expected == "input_busy":
                self.assertIn(outcome, {"input_busy", "input_unknown"})
            else:
                self.assertEqual(outcome, expected)
            self.assertNotIn("PRIVATE-DRAFT", json.dumps(data) + result.stdout + result.stderr)
            self.assertEqual(frame.read_text(), screen)
        self.assertEqual(len(log.read_text().splitlines()), 1)

    def test_nudge_requires_persisted_message_and_matching_live_session(self):
        log = self.fake_herdr()
        self.assertNotEqual(self.nudge().returncode, 0)
        self.send(to="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        self.assertNotEqual(self.nudge("--pane", "w1:p2").returncode, 0)
        for mode in ("missing", "ambiguous", "replaced", "blocked"):
            self.env["FAKE_HERDR_MODE"] = mode
            self.assertNotEqual(self.nudge().returncode, 0, mode)
        self.assertFalse(log.exists())
        self.assertNotIn("nudge_attempts", self.read(me="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa"))

    def test_nudge_once_records_transport_separately_from_receipt(self):
        log = self.fake_herdr()
        self.send(to="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        result = self.nudge("--role", "reviewer")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = json.loads(log.read_text().splitlines()[0])[1]
        self.assertTrue(text.startswith("[codex:reviewer]"))
        self.assertIn("probe-1", text)
        self.assertNotIn("Review artifact A", text)
        data = self.read(me="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        self.assertNotIn("ack", data)
        self.assertEqual(data["nudge_attempts"][0]["outcome"], "transport_accepted")
        self.assertEqual(self.nudge().returncode, 0)
        self.assertEqual(len(log.read_text().splitlines()), 1)

    def test_ack_envelope_is_silent_but_actionable_report_still_wakes(self):
        log = self.fake_herdr()
        self.env["EXPECT_HERDR_SESSION"] = "desktop-test"
        recipient = "cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        for mid, kind in (("ack-only", "ack"), ("report-action", "report")):
            stored = self.run_mail(
                "send",
                "--to",
                recipient,
                "--from",
                "codex:sender",
                "--kind",
                kind,
                "--id",
                mid,
                "--subject",
                kind,
                "--body",
                "Synthetic coordination envelope",
            )
            self.assertEqual(stored.returncode, 0, stored.stderr)

        ack = self.run_mail("nudge", "ack-only", "--to", recipient, "--herdr-session", "desktop-test")
        self.assertEqual(ack.returncode, 0, ack.stderr)
        self.assertNotIn("nudge_attempts", self.read("ack-only", me=recipient))
        self.assertFalse(Path(str(log) + ".calls").exists())
        self.assertFalse(log.exists())

        report = self.run_mail("nudge", "report-action", "--to", recipient, "--herdr-session", "desktop-test")
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertEqual(self.read("report-action", me=recipient)["nudge_attempts"][0]["outcome"], "transport_accepted")
        self.assertEqual(len(log.read_text().splitlines()), 1)

    def test_senders_text_cannot_drive_the_readers_terminal(self):
        subject, body = "hi\x1b]0;x\x07\x1b[2J\nfake  report [completed]", "a\x1b[31m\x9b2J\n\tb\u200cc"
        me, args = "cc:receiver", ("--subject", subject, "--body", body, "--id", "esc")
        self.assertEqual(self.run_mail("send", "--to", me, "--from", "codex:sender", *args).returncode, 0)
        shown = [
            self.run_mail(*args).stdout
            for args in (("inbox", "--me", me), ("status", "--to", me), ("read", "esc", "--me", me))
        ]
        for text in shown:
            self.assertNotRegex(text, "[\x00-\x08\x0b-\x1f\x7f-\x9f]")
        self.assertEqual(len(shown[0].splitlines()), 1)
        self.assertTrue(shown[2].endswith("\n\tb\u200cc\n"))  # lines, tabs and Persian spelling stay

    def test_the_prompt_is_read_last_before_typing(self):
        log = self.fake_herdr("trace")
        self.send(to="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        self.assertEqual(self.nudge().returncode, 0)
        calls = Path(str(log) + ".calls").read_text().split()
        self.assertEqual(calls[-2:], ["read", "prompt"])

    def test_receipt_during_final_composer_check_cancels_transport(self):
        log = self.fake_herdr()
        recipient = "cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        self.send(to=recipient)
        self.env |= {"FAKE_HERDR_ACK_AT_READ": "3", "FAKE_HERDR_ACK_ID": "probe-1", "FAKE_HERDR_ACK_ADDR": recipient}

        result = self.nudge()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        data = self.read(me=recipient)
        self.assertEqual(data["ack"]["state"], "received")
        self.assertEqual(data["nudge_attempts"][0]["outcome"], "skipped_after_receipt")
        self.assertEqual(data["nudge_attempts"][0]["receipt_state"], "received")
        self.assertFalse(log.exists())

    def test_uncertain_transport_is_durable_and_not_automatically_retried(self):
        log = self.fake_herdr("transport_failure")
        self.send(to="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        self.assertNotEqual(self.nudge().returncode, 0)
        self.assertEqual(
            self.read(me="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")["nudge_attempts"][0]["outcome"], "unknown"
        )
        self.assertEqual(self.nudge().returncode, 2)
        self.assertEqual(len(log.read_text().splitlines()), 1)
        self.env["FAKE_HERDR_MODE"] = "normal"
        self.assertEqual(self.nudge("--retry").returncode, 0)
        self.assertEqual(len(log.read_text().splitlines()), 2)

    def test_nudge_skips_received_and_rejects_unsupported_environment(self):
        log = self.fake_herdr()
        self.send(to="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        self.env["HERDR_ENV"] = "0"
        self.assertNotEqual(self.nudge().returncode, 0)
        self.env["HERDR_ENV"] = "1"
        self.assertNotEqual(self.nudge("--via", "cc").returncode, 0)
        self.run_mail("ack", "probe-1", "--me", "cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        self.assertEqual(self.nudge().returncode, 0)
        self.assertFalse(log.exists())

    def test_post_prompt_recipient_change_is_uncertain_and_persisted(self):
        log = self.fake_herdr("post_prompt_replaced")
        self.send(to="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        result = self.nudge()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        attempt = self.read(me="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")["nudge_attempts"][0]
        self.assertEqual(attempt["outcome"], "unknown")
        self.assertIn("different recipient after prompt", attempt["error"])
        self.assertIn("finished_at", attempt)
        self.assertEqual(self.nudge().returncode, 2)
        self.assertEqual(len(log.read_text().splitlines()), 1)

    def test_busy_or_unknown_defers_without_prompt_or_leaking_draft(self):
        for mode, expected in (("input_busy", "input_busy"), ("input_unknown", "input_unknown")):
            with self.subTest(mode=mode):
                log = self.fake_herdr(mode)
                self.send(mode, to="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
                result = self.run_mail(
                    "nudge", mode, "--to", "cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "--input-wait", ".3"
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                data = self.read(mode, me="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
                # A subprocess can exhaust the 0.3s budget before its busy
                # frame returns. Both outcomes must defer; exact parsing is
                # asserted separately without a wall-clock dependency.
                self.assertIn(data["nudge_attempts"][0]["outcome"], {expected, "input_unknown"})
                self.assertNotIn("ack", data)
                self.assertNotIn("PRIVATE-DRAFT", json.dumps(data) + result.stdout + result.stderr)
                self.assertFalse(log.exists())

    def test_busy_then_empty_can_send_but_final_late_draft_cannot(self):
        log = self.fake_herdr("busy_then_empty")
        self.send(to="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        self.assertEqual(self.nudge("--input-wait", "5").returncode, 0)  # a loaded machine is slow to answer
        self.assertEqual(len(log.read_text().splitlines()), 1)
        self.env["FAKE_HERDR_MODE"] = "late_draft"
        Path(str(log) + ".reads").unlink()
        self.send("late", to="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        result = self.run_mail("nudge", "late", "--to", "cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(
            self.read("late", me="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")["nudge_attempts"][0]["outcome"],
            "input_busy",
        )
        self.assertEqual(len(log.read_text().splitlines()), 1)

    def test_guard_cannot_be_bypassed_by_invalid_wait(self):
        log = self.fake_herdr()
        self.send(to="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        for wait in ("0", "-1", "6", "nan", "inf"):
            self.assertEqual(self.nudge("--input-wait", wait).returncode, 2)
        self.assertFalse(log.exists())

    def test_transient_unknown_resets_stability_and_recovers_within_wait(self):
        log = self.fake_herdr("empty_unknown_empty")
        self.send(to="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")

        # Real fake-Herdr processes, but no wall-clock budget: on a loaded machine
        # five captures can outlast 5s. ComposerTests covers the deadline itself.
        def unhurried(real):
            return lambda target, harness, _seconds, session=None: real(target, harness, 60, session=session)

        args = SimpleNamespace(
            msg_id="probe-1",
            to="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
            via="herdr",
            herdr_session=None,
            role="peer",
            retry=False,
            pane=None,
            input_wait=5,
        )
        store.root.cache_clear()
        try:
            with (
                patch.dict(os.environ, self.env),
                patch.object(herdr, "wait_for_empty", unhurried(herdr.wait_for_empty)),
                patch.object(herdr, "read_composer", unhurried(herdr.read_composer)),
            ):
                self.assertEqual(wake.cmd_nudge(args), 0)
        finally:
            store.root.cache_clear()
        # empty -> unknown -> empty -> empty, then the final pre-prompt read.
        self.assertEqual(int(Path(str(log) + ".reads").read_text()), 5)
        self.assertEqual(len(log.read_text().splitlines()), 1)

    def block_herdr(self, phase):
        entered, release = self.base / f"entered-{phase}", self.base / f"release-{phase}"
        self.env |= {
            "FAKE_HERDR_BLOCK_PHASE": phase,
            "FAKE_HERDR_ENTERED": str(entered),
            "FAKE_HERDR_RELEASE": str(release),
        }
        return entered, release

    def start_nudge(self, mid):
        return subprocess.Popen(
            [sys.executable, "-m", "crossmail.cli", "nudge", mid, "--to", "cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa"],
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def await_barrier(self, entered, count=1):
        deadline = time.monotonic() + 3
        while len(list(entered.parent.glob(entered.name + ".*"))) < count and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertGreaterEqual(
            len(list(entered.parent.glob(entered.name + ".*"))), count, "Herdr subprocess did not reach the barrier"
        )

    def test_slow_herdr_never_blocks_mail_and_concurrent_receipt_survives(self):
        self.fake_herdr()
        recipient = "cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        agent = {
            "agent": "claude",
            "agent_session": {"value": recipient.split(":")[1]},
            "agent_status": "idle",
            "pane_id": "w1:p1",
        }
        original_run = subprocess.run
        for phase in ("list", "get", "read", "prompt"):
            with self.subTest(phase=phase):
                mid = f"slow-{phase}"
                self.send(mid, to=recipient)
                entered, release = threading.Event(), threading.Event()

                def transport(command, **kwargs):
                    if command[0] != "herdr":
                        return original_run(command, **kwargs)
                    if command[2] == phase:
                        entered.set()
                        if not release.wait(8):
                            raise subprocess.TimeoutExpired(command, 8)
                    body = (
                        framed()
                        if command[2] == "read"
                        else json.dumps({"result": {"agents": [agent]} if command[2] == "list" else {"agent": agent}})
                    )
                    return subprocess.CompletedProcess(command, 0, body)

                args = SimpleNamespace(
                    msg_id=mid,
                    to=recipient,
                    via="herdr",
                    herdr_session=None,
                    role="peer",
                    retry=False,
                    pane=None,
                    input_wait=2,
                )
                store.root.cache_clear()
                try:
                    with (
                        patch.dict(os.environ, self.env),
                        patch.object(subprocess, "run", side_effect=transport),
                        concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool,
                    ):
                        future = pool.submit(wake.cmd_nudge, args)
                        try:
                            self.assertTrue(entered.wait(3), "Herdr I/O did not reach the barrier")
                            # Test the lock boundary independently of subprocess startup/deadlines.
                            for operation in (
                                ["send", "--to", "agy:other", "--from", "codex:sender", "--subject", "unrelated"],
                                ["inbox", "--me", recipient, "--json"],
                                ["ack", mid, "--me", recipient],
                            ):
                                try:
                                    result = subprocess.run(
                                        [sys.executable, "-m", "crossmail.cli", *operation],
                                        env=self.env,
                                        capture_output=True,
                                        text=True,
                                        timeout=2,
                                    )
                                except subprocess.TimeoutExpired:
                                    self.fail(f"{operation[0]} blocked by external Herdr {phase}")
                                self.assertEqual(result.returncode, 0, result.stderr)
                                self.assertFalse(future.done(), "Herdr barrier exited before mailbox operation")
                        finally:
                            release.set()
                        self.assertEqual(future.result(timeout=12), 0)
                finally:
                    store.root.cache_clear()
                data = self.read(mid, me=recipient)
                self.assertEqual(data["ack"]["state"], "received")
                self.assertFalse(
                    (self.base / f"mail/cc_5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa/inbox/{mid}.json").exists()
                )
                if phase == "prompt":
                    self.assertEqual(data["nudge_attempts"][0]["outcome"], "transport_accepted")
                else:
                    self.assertNotIn("nudge_attempts", data)

    def test_competing_nudges_claim_only_one_attempt_after_discovery(self):
        log = self.fake_herdr()
        self.send(to="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        entered, release = self.block_herdr("get")
        procs = [self.start_nudge("probe-1") for _ in range(2)]
        try:
            self.await_barrier(entered, count=2)
        finally:
            release.touch()
            outputs = [p.communicate(timeout=12) for p in procs]
        self.assertIn(0, [p.returncode for p in procs], outputs)
        self.assertTrue(all(p.returncode in {0, 2} for p in procs), outputs)
        self.assertEqual(len(log.read_text().splitlines()), 1)
        self.assertEqual(len(self.read(me="cc:5e551047-aaaa-aaaa-aaaa-aaaaaaaaaaaa")["nudge_attempts"]), 1)


if __name__ == "__main__":
    unittest.main()
