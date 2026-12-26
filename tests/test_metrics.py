# SPDX-License-Identifier: GPL-3.0-or-later
import copy
import os
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest import mock

from ryuoctl import config as c
from ryuoctl import metrics as m


class Render(unittest.TestCase):
    def test_text_format_help_type_labels_and_escaping(self):
        fams = [m.Family("x_bytes_total", "counter", "Bytes").add(12.0, dev='a"b\\c\nd'),
                m.Family("x_ratio", "gauge", "Ratio").add(0.25),
                m.Family("x_empty", "gauge", "Skipped when it has no samples")]
        text = m.render(fams)
        self.assertEqual(text, "# HELP x_bytes_total Bytes\n# TYPE x_bytes_total counter\n"
                               'x_bytes_total{dev="a\\"b\\\\c\\nd"} 12\n'
                               "# HELP x_ratio Ratio\n# TYPE x_ratio gauge\nx_ratio 0.25\n")

    def test_none_values_are_dropped(self):
        self.assertEqual(m.Family("x", "gauge", "h").add(None).samples, [])


class Exporter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_serves_metrics_from_this_machine(self):
        e = m.Exporter(copy.deepcopy(c.DEFAULTS), "127.0.0.1", 0)    # any free port
        try:
            r = urllib.request.urlopen(e.url, timeout=10)
            self.assertEqual(r.headers["Content-Type"], m.CONTENT_TYPE)
            body = r.read().decode()
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(e.url.replace("/metrics", "/nope"), timeout=10)
            self.assertEqual(cm.exception.code, 404)
            cm.exception.close()
        finally:
            e.close()
        self.assertIn('ryuoctl_info{version="', body)
        self.assertIn("# TYPE ryuoctl_network_receive_bytes_total counter", body)
        self.assertIn("ryuoctl_service_up 0", body)        # no service in this runtime dir
        for line in body.splitlines():
            if line and not line.startswith("#"):
                name = line.split("{")[0].split(" ")[0]
                self.assertTrue(name.startswith("ryuoctl_"), line)
                float(line.rsplit(" ", 1)[1])

    def test_fan_lights_are_reported_only_while_enabled(self):
        name = "ryuoctl_fan_lights_connected"
        for lights, want in ((None, None), ({"device": None}, 0), ({"device": "/dev/hidraw9"}, 1)):
            with mock.patch("ryuoctl.runtime.read_state", return_value={"lights": lights}):
                e = m.Exporter(copy.deepcopy(c.DEFAULTS), "127.0.0.1", 0)
                try:
                    body = urllib.request.urlopen(e.url, timeout=10).read().decode()
                finally:
                    e.close()
            if want is None:
                self.assertNotIn(name, body)
            else:
                self.assertIn(f"\n{name} {want}\n", body)


class Dashboard(unittest.TestCase):
    def test_committed_dashboard_matches_its_generator(self):
        import importlib.util
        from pathlib import Path
        path = Path(__file__).resolve().parent.parent / "monitoring" / "make_dashboard.py"
        spec = importlib.util.spec_from_file_location("make_dashboard", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.OUT.read_text(), mod.render(),
                         "run python3 monitoring/make_dashboard.py")
        # every metric the dashboard queries is one the exporter can produce
        import re
        exprs = " ".join(t["expr"] for p in mod.dashboard()["panels"] for t in p.get("targets", []))
        src = (path.parent.parent / "src" / "ryuoctl" / "metrics.py").read_text()
        for name in set(re.findall(r"ryuoctl_[a-z_]+", exprs)):
            self.assertIn(f'"{name}"', src, name)


class Config(unittest.TestCase):
    def test_listen_is_validated(self):
        self.assertEqual(c.parse_listen("127.0.0.1:9787"), ("127.0.0.1", 9787))
        self.assertEqual(c.parse_listen("[::1]:9787"), ("::1", 9787))
        self.assertEqual(c.parse_listen(":9787"), ("", 9787))
        for bad in ("9787", "host:", "host:70000", "host:x"):
            with self.assertRaises(ValueError):
                c.parse_listen(bad)
        x = copy.deepcopy(c.DEFAULTS)
        x["metrics"]["listen"] = "nope"
        with self.assertRaises(c.ConfigError):
            c.validate(x)


if __name__ == "__main__":
    unittest.main()
