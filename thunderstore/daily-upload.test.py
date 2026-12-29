#!/usr/bin/env python3
"""Tests for daily-upload.py, no network. python -I thunderstore/daily-upload.test.py"""
import datetime as dt
import importlib.util
import pathlib
import unittest

spec = importlib.util.spec_from_file_location("daily", pathlib.Path(__file__).with_name("daily-upload.py"))
daily = importlib.util.module_from_spec(spec)
spec.loader.exec_module(daily)

TODAY = dt.date(2026, 12, 29)


def pkg(version, created="2026-12-20T10:00:00Z", status="approved"):
    return {"latest": {"version_number": version, "date_created": created},
            "community_listings": [{"review_status": status}]}


class Index:
    def __init__(self, packages):
        self.packages = packages  # name -> (latest, [all versions])

    def package(self, team, name):
        return pkg(self.packages[name][0]) if name in self.packages else None

    def has_version(self, team, name, version):
        return name in self.packages and version in self.packages[name][1]


def cand(version, *deps):
    return {"version": version, "manifest": {"dependencies": list(deps)}}


class Listing(unittest.TestCase):
    def reason(self, package, version="2.0.0"):
        try:
            daily.check_listing(package, version, TODAY)
        except daily.Skip as e:
            return str(e)
        return None

    def test_new_package_and_bigger_jump_go_up(self):
        self.assertIsNone(self.reason(None))
        self.assertIsNone(self.reason(pkg("1.2.0")))

    def test_skips(self):
        self.assertIn("rejected", self.reason(pkg("1.0.0", status="rejected")))
        self.assertIn("up to date", self.reason(pkg("2.0.0")))
        self.assertIn("up to date", self.reason(pkg("10.0.0")))

    def test_rejected_goes_up_only_when_asked(self):
        daily.check_listing(pkg("1.0.0", status="rejected"), "2.0.0", TODAY, allow_rejected=True)

    def test_today_is_german_time(self):
        # 23:30 UTC on the 28th is already the 29th in Germany.
        self.assertIn("today", self.reason(pkg("1.0.0", "2026-12-28T23:30:00Z")))
        self.assertIsNone(self.reason(pkg("1.0.0", "2026-12-28T22:30:00Z")))

    def test_mods_txt(self):
        text = "# ScheduleOne-A\nScheduleOne-B\nScheduleOne-C resubmit=1.2.4\n"
        self.assertEqual(daily.read_mods(text), {"ScheduleOne-B": None, "ScheduleOne-C": "1.2.4"})
        with self.assertRaises(ValueError):
            daily.read_mods("ScheduleOne-C typo")


class Dependencies(unittest.TestCase):
    def test_library_goes_first_and_a_skipped_pin_is_raised(self):
        c = {"Based": cand("2.0.0", "DooDesch-Personnel-2.9.11", "ifBars-S1API_Forked-3.3.0"),
             "Personnel": cand("2.9.13")}
        index = Index({"Personnel": ("2.9.10", ["2.9.10"]), "S1API_Forked": ("3.3.0", ["3.3.0"])})
        ordered, blocked = daily.resolve(c, index)
        self.assertEqual(ordered, ["Personnel", "Based"])
        self.assertEqual(blocked, {})
        self.assertEqual(c["Based"]["manifest"]["dependencies"][0], "DooDesch-Personnel-2.9.13")

    def test_existing_pin_stays(self):
        c = {"Snitch": cand("2.4.0", "DooDesch-Sideload-1.38.5")}
        daily.resolve(c, Index({"Sideload": ("1.38.5", ["1.38.5"])}))
        self.assertEqual(c["Snitch"]["manifest"]["dependencies"], ["DooDesch-Sideload-1.38.5"])

    def test_missing_library_blocks_the_mod_and_its_users(self):
        c = {"A": cand("1.0.0", "DooDesch-Lib-2.0.0"), "B": cand("1.0.0", "DooDesch-A-1.0.0")}
        ordered, blocked = daily.resolve(c, Index({"Lib": ("1.0.0", ["1.0.0"])}))
        self.assertEqual(ordered, [])
        self.assertEqual(sorted(blocked), ["A", "B"])


if __name__ == "__main__":
    unittest.main()
