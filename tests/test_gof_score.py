"""Unit tests for the Gulf of Finland risk engine. Run: python -m unittest discover -s tests"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import gof_score as g  # noqa: E402

CFG = json.loads((ROOT / "config" / "gof.json").read_text(encoding="utf-8"))


class Scoring(unittest.TestCase):
    def test_clean_vessel_is_green(self):
        s, b = g.score_vessel({"ship_type": 80}, CFG, 12, 2026)
        self.assertEqual(s, 0)
        self.assertEqual(g.tier(s), "green")
        self.assertEqual(len(b), 8)

    def test_unknown_facts_add_nothing(self):
        s, b = g.score_vessel({"ship_type": 80, "ig_pi": None, "build_year": None, "ice_class": ""}, CFG, 1, 2026)
        self.assertEqual(s, 0)
        self.assertTrue(all(i["status"] in ("no", "unknown") for i in b))

    def test_weights_add_up_and_cap_at_100(self):
        v = {"ship_type": 81, "sanctions": ["EU", "UK"], "false_flag": True, "ig_pi": False, "build_year": 2003,
             "ice_class": "none", "owner_manager_sanctioned": True, "captain_links": ["x"], "ais_gaps_30d": 3}
        s, b = g.score_vessel(v, CFG, 1, 2026)
        self.assertEqual(sum(i["points"] for i in b), 40 + 35 + 25 + 20 + 20 + 20 + 15 + 15)
        self.assertEqual(s, 100)
        self.assertEqual(g.tier(s), "red")

    def test_sanctions_tiers(self):
        # EU / US / UK: always critical
        for progs in (["US"], ["EU", "UK"], ["EU", "UA"]):
            s, _ = g.score_vessel({"ship_type": 80, "sanctions": progs}, CFG, 6, 2026)
            self.assertEqual(g.tier(s), "red", progs)
        # Ukrainian register or other lists only: elevated, not critical by itself
        for progs in (["UA"], ["CA"], ["other"]):
            s, b = g.score_vessel({"ship_type": 80, "sanctions": progs}, CFG, 6, 2026)
            self.assertEqual(g.tier(s), "yellow", progs)
            self.assertEqual(b[0]["points"], 0)
        # ...but critical together with other factors
        s, _ = g.score_vessel({"ship_type": 80, "sanctions": ["UA"], "false_flag": True, "ig_pi": False, "ais_gaps_30d": 2}, CFG, 6, 2026)
        self.assertEqual(g.tier(s), "red")
        _, b = g.score_vessel({"ship_type": 80, "sanctions": ["US"]}, CFG, 6, 2026)
        self.assertEqual(b[0]["points"], 40)
        s, _ = g.score_vessel({"ship_type": 80, "false_flag": True}, CFG, 6, 2026)
        self.assertEqual(s, 35)

    def test_ig_pi_states(self):
        b = dict((i["key"], i) for i in g.score_vessel({"ship_type": 80, "ig_pi": False}, CFG, 6, 2026)[1])
        self.assertEqual(b["no_ig_pi"]["points"], 25)
        b = dict((i["key"], i) for i in g.score_vessel({"ship_type": 80, "ig_pi": None}, CFG, 6, 2026)[1])
        self.assertEqual((b["no_ig_pi"]["points"], b["no_ig_pi"]["status"]), (0, "unknown"))
        b = dict((i["key"], i) for i in g.score_vessel({"ship_type": 80, "ig_pi": True}, CFG, 6, 2026)[1])
        self.assertEqual(b["no_ig_pi"]["points"], 0)

    def test_ice_class_only_in_winter(self):
        v = {"ship_type": 80, "ice_class": "none"}
        self.assertEqual(g.score_vessel(v, CFG, 7, 2026)[0], 0)
        self.assertEqual(g.score_vessel(v, CFG, 12, 2026)[0], 20)

    def test_age_only_for_tankers_over_18(self):
        self.assertEqual(g.score_vessel({"ship_type": 80, "build_year": 2008}, CFG, 6, 2026)[0], 0)
        self.assertEqual(g.score_vessel({"ship_type": 80, "build_year": 2007}, CFG, 6, 2026)[0], 20)
        self.assertEqual(g.score_vessel({"ship_type": 70, "build_year": 1990}, CFG, 6, 2026)[0], 0)

    def test_tiers(self):
        self.assertEqual(g.tier(30), "green")
        self.assertEqual(g.tier(31), "yellow")
        self.assertEqual(g.tier(60), "yellow")
        self.assertEqual(g.tier(61), "red")


class Geometry(unittest.TestCase):
    def test_gate_direction(self):
        gate = CFG["gate"]["line"]
        self.assertEqual(g.gate_crossing([22.7, 59.5], [23.6, 59.6], gate), "in")
        self.assertEqual(g.gate_crossing([23.6, 59.6], [22.7, 59.5], gate), "out")
        self.assertIsNone(g.gate_crossing([24.0, 59.6], [25.0, 59.7], gate))

    def test_spoofing_speed(self):
        # Helsinki -> Tallinn (about 80 km) in 10 minutes is impossible for a tanker
        self.assertGreater(g.implied_speed_kn([24.95, 60.15], 0, [24.75, 59.44], 600), 35)
        self.assertLess(g.implied_speed_kn([24.95, 60.15], 0, [24.95, 60.10], 3600), 35)

    def test_cable_buffer(self):
        c = next(x for x in CFG["cables"] if x["id"] == "balticconnector")
        self.assertLess(g.dist_to_line_km([24.09, 59.70], c["line"]), 2)
        self.assertGreater(g.dist_to_line_km([25.0, 59.70], c["line"]), 2)

    def test_ports_and_destination(self):
        ports = CFG["russian_ports"]
        self.assertEqual(g.port_zone([28.35, 59.70], ports), "ust-luga")
        self.assertIsNone(g.port_zone([25.0, 59.8], ports))
        self.assertEqual(g.destination_port("RU ULU / UST-LUGA", ports), "ust-luga")
        self.assertIsNone(g.destination_port("FOR ORDERS", ports))

    def test_flag_from_mmsi(self):
        self.assertEqual(g.flag_from_mmsi(273270940), ("273", "RU"))
        self.assertEqual(g.flag_from_mmsi(655123456)[1], "MW")
        self.assertEqual(g.flag_from_mmsi(123)[0], "")


if __name__ == "__main__":
    unittest.main()
