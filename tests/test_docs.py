# SPDX-License-Identifier: GPL-3.0-or-later
"""The documents against the code.

A command, option, setting, variable, metric, timing or adb command that the
code has and the documents don't fails here, and so does one the documents
kept after the code dropped it. Each message names what is missing.
"""
from __future__ import annotations

import argparse
import ast
import importlib
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ryuoctl import cli, config, dash, metrics, readouts

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "ryuoctl"


def doc(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def outside_code(text: str) -> str:
    return re.sub(r"^```.*?^```", "", text, flags=re.S | re.M)


def section(text: str, heading: str) -> str:
    """The text under a heading, up to the next one of its level or above."""
    level = len(heading) - len(heading.lstrip("#"))
    m = re.search(rf"^{re.escape(heading)}\n(.*?)(?=^#{{1,{level}}} |\Z)", text, re.S | re.M)
    if not m:
        raise AssertionError(f"no section {heading!r}")
    return m.group(1)


def rows(text: str) -> list[list[str]]:
    """Every table row as cells, without the header and the rule."""
    out = []
    for block in re.findall(r"(?:^\|.*\n)+", text + "\n", re.M):
        lines = block.strip().splitlines()[2:]
        out += [[c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", ln)[1:-1]] for ln in lines]
    return out


def commands(parser: argparse.ArgumentParser, path: tuple = ()):
    """(path, long options) of every command, subcommands included."""
    options = [o for a in parser._actions for o in a.option_strings
               if o.startswith("--") and o not in ("--help", "--version")]
    subs = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    if path and not subs:
        yield " ".join(path), options
    for action in subs:
        for name, child in action.choices.items():
            yield from commands(child, path + (name,))


class Commands(unittest.TestCase):
    def test_every_command_has_a_section_that_names_its_options(self):
        text = doc("docs/commands.md")
        found = dict(commands(cli.build_parser()))
        self.assertEqual(set(re.findall(r"^### `ryuoctl ([^`]+)`$", text, re.M)), set(found))
        for name, options in found.items():
            body = section(text, f"### `ryuoctl {name}`")
            for option in options:
                self.assertRegex(body, re.escape(option) + r"(?![\w-])", f"ryuoctl {name}")

    def test_the_overview_lists_every_top_level_command(self):
        listed = [re.search(r"`ryuoctl ([\w-]+)`", r[0]).group(1)
                  for r in rows(doc("docs/commands.md").split("## Look")[0])]
        self.assertEqual(sorted(listed), sorted({n.split()[0] for n, _ in commands(cli.build_parser())}))

    def test_service_actions_and_choices_are_described(self):
        text = doc("docs/commands.md")
        sub = next(a for a in cli.build_parser()._actions if isinstance(a, argparse._SubParsersAction))
        for name in ("service", "config", "screen", "dash"):
            choices = next(a.choices for a in sub.choices[name]._actions if a.choices)
            for choice in choices:
                self.assertRegex(section(text, f"### `ryuoctl {name}`"), rf"\b{choice}\b", name)


class Settings(unittest.TestCase):
    def test_every_key_is_listed_with_its_default_and_its_set_name(self):
        text = doc("docs/configuration.md")
        set_names = {(sec, key): name for name, (sec, key, _) in cli.SET_KEYS.items()}
        for sec in ("screen", "telemetry", "dash", "metrics"):
            table = {r[0].strip("`"): r for r in rows(section(text, f"### `[{sec}]`"))}
            self.assertEqual(set(table), set(config.DEFAULTS[sec]), sec)
            for key, value in config.DEFAULTS[sec].items():
                if key != "widgets":            # too long for a cell; the text under the table lists them
                    self.assertEqual(table[key][2], f"`{config._val(value)}`", f"default of {sec}.{key}")
                name = set_names.get((sec, key))
                self.assertEqual(table[key][1] == f"`{name}`", name is not None, f"set name of {sec}.{key}")
        for item in config.DEFAULTS["screen"]["widgets"]:
            self.assertIn(item, text)

    def test_the_example_file_has_every_key(self):
        text = doc("config.example.toml")
        for sec in ("screen", "telemetry", "dash", "metrics"):
            part = re.search(rf"^\[{sec}\]$(.*?)(?=^\[|\Z)", text, re.S | re.M).group(1)
            self.assertEqual(set(re.findall(r"^(\w+) = ", part, re.M)), set(config.DEFAULTS[sec]), sec)

    def test_readout_keys_and_sources(self):
        body = section(doc("docs/configuration.md"), "## Custom readouts")
        first = [r[0].strip("`") for r in rows(body)]
        used = set(re.findall(r"spec(?:\.get\(|\[)\"(\w+)\"", Path(readouts.__file__).read_text()))
        self.assertEqual({c for c in first if ":" not in c}, used)
        self.assertEqual({c.split(":")[0] + ":" for c in first if ":" in c}, set(config.READOUT_SOURCES))

    def test_every_variable_of_ours_is_listed(self):
        body = section(doc("docs/configuration.md"), "## Environment variables")
        files = [*SRC.rglob("*.py"), ROOT / "install.sh", *(ROOT / "scripts").glob("*.sh")]
        used = {v for f in files for v in re.findall(r"\bRYUOCTL_[A-Z_]+\b", f.read_text(encoding="utf-8"))}
        self.assertEqual({r[0].strip("`") for r in rows(body)}, used)


class Metrics(unittest.TestCase):
    def setUp(self):
        self.table = {r[0].strip("`"): r for r in rows(section(doc("docs/metrics.md"), "## Every metric"))}

    def test_every_metric_is_listed_with_its_type(self):
        source = Path(metrics.__file__).read_text(encoding="utf-8")
        declared = dict(re.findall(r'\bF\("(\w+)", "(\w+)"', source))
        self.assertEqual({name: r[1] for name, r in self.table.items()}, declared)

    def test_the_labels_this_pc_exports_are_the_documented_ones(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": d}):
            cfg = config._merge(config.DEFAULTS, {"readout": [{"label": "x", "source": "file:/dev/null"}]})
            families = metrics.Collector(cfg).collect()
        for family in families:
            for labels, _ in family.samples[:1]:
                self.assertEqual(re.findall(r"`(\w+)`", self.table[family.name][2]), list(labels), family.name)


class Service(unittest.TestCase):
    def test_the_timings_are_the_codes(self):
        listed = rows(section(doc("docs/service.md"), "## Timings"))
        self.assertGreater(len(listed), 8)
        for name, seconds, _ in listed:
            module, constant = name.strip("`").split(".")
            self.assertEqual(float(seconds), getattr(importlib.import_module(f"ryuoctl.{module}"), constant), name)


class AdbSurface(unittest.TestCase):
    """The cooler's adb is a root shell, so README's list of what runs over it has to be complete."""

    @staticmethod
    def _payload(node) -> str:
        """The first word of a shell command: a literal, an f-string or a constant of dash.py."""
        if isinstance(node, ast.JoinedStr):
            node = node.values[0]
        text = node.value if isinstance(node, ast.Constant) else getattr(dash, node.id)
        return re.match(r"\w+", text).group(0)

    @classmethod
    def used(cls, source: str) -> set[tuple]:
        """(subcommand, first word of a shell payload) of every adb call in a module."""
        out = set()
        for node in ast.walk(ast.parse(source)):
            args = []
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "_adb":        # self._adb("x", …)
                args = node.args
            elif isinstance(node, ast.BinOp) and isinstance(node.right, ast.List) \
                    and isinstance(node.left, ast.Call) and getattr(node.left.func, "id", "") == "_adb":
                args = node.right.elts                                                          # _adb(serial) + ["x", …]
            if args:
                word = ast.literal_eval(args[0])
                out.add((word, cls._payload(args[1]) if word == "shell" else ""))
        return out

    def test_readme_lists_every_adb_command_and_the_module_that_runs_it(self):
        code = {(path.name, *call) for path in SRC.rglob("*.py")
                for call in self.used(path.read_text(encoding="utf-8"))}
        listed = set()
        for command, modules, _ in rows(section(doc("README.md"), "## Safety")):
            words = command.strip("`").split()
            payload = re.match(r"\w+", words[1]).group(0) if words[0] == "shell" else ""
            listed |= {(m, words[0], payload) for m in re.findall(r"`(\w+\.py)`", modules)}
        self.assertEqual(listed, code)

    def test_a_new_adb_command_is_noticed(self):
        self.assertEqual(self.used('self._adb("reboot")\n_adb(s) + ["root"]\nself._adb("shell", f"rm {x}")'),
                         {("reboot", ""), ("root", ""), ("shell", "rm")})

    def test_the_paths_and_names_in_the_list_are_the_codes(self):
        body = section(doc("README.md"), "## Safety")
        for text in (dash.DEVICE_JAR, dash.SOCKET, dash.MAIN_CLASS, dash.KILL.split(" ; ")[0], "/sdcard/pcMedia/"):
            self.assertIn(text, body)


class Links(unittest.TestCase):
    FILES = ["README.md", "AGENTS.md", "NOTICE.md", *sorted(f"docs/{p.name}" for p in (ROOT / "docs").glob("*.md"))]

    @staticmethod
    def anchors(text: str) -> set[str]:
        heads = re.findall(r"^#+ (.+)$", outside_code(text), re.M)
        return {re.sub(r"[^\w\- ]", "", h.replace("`", "").lower()).replace(" ", "-") for h in heads}

    def test_every_relative_link_and_anchor_resolves(self):
        for name in self.FILES:
            for target in re.findall(r"\]\(([^)\s]+)\)", outside_code(doc(name))):
                if re.match(r"\w+:", target):
                    continue
                path, _, anchor = target.partition("#")
                there = (ROOT / name).parent / path if path else ROOT / name
                self.assertTrue(there.exists(), f"{name} links to {target}")
                if anchor:
                    self.assertIn(anchor, self.anchors(there.read_text(encoding="utf-8")), f"{name} links to {target}")

    def test_the_index_lists_every_document(self):
        index = doc("docs/README.md").split("AUTO:docs-index:start")[1]
        for path in (ROOT / "docs").glob("*.md"):
            if path.name != "README.md":
                self.assertIn(f"({path.name})", index)


if __name__ == "__main__":
    unittest.main()
