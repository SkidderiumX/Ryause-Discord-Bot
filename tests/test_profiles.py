"""Offline unit tests: ``python -m unittest discover -s tests``."""

from __future__ import annotations

import hashlib
import json
import unittest

from ryause_bot.catalogue import Catalogue, _parse, normalise_query
from ryause_bot.profiles import (
    MAX_BYTES,
    ProfileError,
    decode,
    sha1_hex,
    slugify,
    suggest_name,
    valid_name,
    validate,
)
from ryause_bot.store import _sanitise


def profile_bytes(document: dict, encoding: str = "utf-8", *, raw: bool = False) -> bytes:
    text = json.dumps(document, indent=4, ensure_ascii=not raw)
    return text.encode(encoding)


class NameRules(unittest.TestCase):
    def test_accepts_what_the_client_accepts(self):
        for name in ["Closest", "3fmc", "op-3fmc-hvh", "my config", "a_b", "x" * 14]:
            self.assertTrue(valid_name(name), name)

    def test_rejects_what_the_client_rejects(self):
        for name in ["", "x" * 15, "a/b", "a.b", "café", "a:b", "name!"]:
            self.assertFalse(valid_name(name), name)

    def test_slugify_strips_unsafe_characters(self):
        self.assertEqual(slugify("3fmc"), "3fmc")
        self.assertEqual(slugify("Closest"), "Closest")
        self.assertEqual(slugify("my config"), "my-config")
        self.assertLessEqual(len(slugify("Hypixel config tụnghi")), 14)
        self.assertNotIn(" ", slugify("some long title here"))
        self.assertEqual(slugify("!!!"), "profile")
        self.assertEqual(slugify("café setup"), "cafe-setup")

    def test_suggest_name_stays_within_the_limit(self):
        candidate = suggest_name("long-profile-name", {"long-profile-name"})
        self.assertTrue(valid_name(candidate))
        self.assertNotEqual(candidate, "long-profile-name")


class Validation(unittest.TestCase):
    def test_accepts_a_minimal_profile(self):
        parsed = validate(profile_bytes({"keybind": 0, "modules": [{"name": "KillAura"}]}))
        self.assertEqual(parsed.module_count, 1)
        # "utf-8-sig" also accepts plain UTF-8 without a BOM, which is what the
        # client writes on Linux/macOS.
        self.assertEqual(parsed.encoding, "utf-8-sig")

    def test_rejects_non_json(self):
        with self.assertRaises(ProfileError):
            validate(b"<html>not a profile</html>")

    def test_rejects_missing_modules(self):
        with self.assertRaises(ProfileError):
            validate(profile_bytes({"keybind": 0}))

    def test_rejects_a_json_array(self):
        with self.assertRaises(ProfileError):
            validate(b"[1, 2, 3]")

    def test_rejects_empty_module_list(self):
        with self.assertRaises(ProfileError):
            validate(profile_bytes({"modules": []}))

    def test_rejects_oversized_files(self):
        with self.assertRaises(ProfileError):
            validate(b"x" * (MAX_BYTES + 1))

    def test_accepts_cp1252_like_the_official_files(self):
        document = {"keybind": 0, "modules": [{"name": "Scaffold §"}]}
        data = profile_bytes(document, "cp1252", raw=True)
        parsed = validate(data)
        self.assertEqual(parsed.encoding, "cp1252")

    def test_sha1_covers_the_original_bytes(self):
        data = profile_bytes({"modules": [{"name": "Scaffold §"}]}, "cp1252", raw=True)
        parsed = validate(data)
        self.assertEqual(parsed.sha1, hashlib.sha1(data).hexdigest())
        self.assertEqual(parsed.sha1, sha1_hex(data))

    def test_decode_reports_the_encoding(self):
        _, document = decode(profile_bytes({"modules": [{"name": "A"}]}))
        self.assertEqual(document["modules"][0]["name"], "A")


class CatalogueParsing(unittest.TestCase):
    def test_parses_both_repositories_shapes(self):
        index = _parse(
            json.dumps(
                {
                    "schema": 1,
                    "name": "Ryause Community Profiles",
                    "client": "Ryause b1",
                    "mc": "1.8.9",
                    "updated": "2026-12-10",
                    "profiles": [
                        {
                            "file": "Starter",
                            "title": "Starter",
                            "author": "SkidderiumX",
                            "description": "template",
                            "mc": "1.8.9",
                            "sha1": "A" * 40,
                        }
                    ],
                }
            )
        )
        self.assertEqual(index.name, "Ryause Community Profiles")
        self.assertEqual(index.profiles[0].file, "Starter")
        self.assertEqual(index.profiles[0].sha1, "a" * 40)

    def test_skips_entries_without_a_file(self):
        index = _parse(json.dumps({"profiles": [{"title": "broken"}]}))
        self.assertEqual(index.profiles, [])


class FilterSanitising(unittest.TestCase):
    def test_keeps_search_usable_and_drops_syntax(self):
        self.assertEqual(_sanitise("kill aura"), "kill aura")
        self.assertEqual(_sanitise("a,b(c)"), "abc")
        self.assertEqual(_sanitise("***"), "%")


class QueryAliases(unittest.TestCase):
    def test_all_and_friends_mean_no_filter(self):
        for value in ["all", "ALL", "  All  ", "*", "everything", "any", "", "   ", None]:
            self.assertIsNone(normalise_query(value), value)

    def test_real_queries_are_kept(self):
        self.assertEqual(normalise_query("alpha"), "alpha")
        self.assertEqual(normalise_query(" kill aura "), "kill aura")
        self.assertEqual(normalise_query("alloy"), "alloy")


class CatalogueSearch(unittest.TestCase):
    def build(self) -> Catalogue:
        catalogue = Catalogue("SkidderiumX/Ryause-Official-Profiles")
        catalogue._index = _parse(
            json.dumps(
                {
                    "profiles": [
                        {"file": "Alpha", "title": "Alpha", "author": "hb", "description": "closet"},
                        {"file": "Beta", "title": "Beta", "author": "ryause", "description": "blatant"},
                    ]
                }
            )
        )
        return catalogue

    def test_all_returns_every_entry(self):
        catalogue = self.build()
        for query in ["all", "ALL", "*", "everything", None, ""]:
            self.assertEqual(len(catalogue.search(query)), 2, query)

    def test_search_still_filters(self):
        catalogue = self.build()
        self.assertEqual([entry.file for entry in catalogue.search("alpha")], ["Alpha"])
        self.assertEqual([entry.file for entry in catalogue.search("blatant")], ["Beta"])
        self.assertEqual(catalogue.search("nothing"), [])

    def test_no_cap_by_default(self):
        catalogue = Catalogue("SkidderiumX/Ryause-Official-Profiles")
        catalogue._index = _parse(
            json.dumps({"profiles": [{"file": f"p{i}", "title": f"p{i}"} for i in range(60)]})
        )
        self.assertEqual(len(catalogue.search("all")), 60)
        self.assertEqual(len(catalogue.search("all", limit=10)), 10)


if __name__ == "__main__":
    unittest.main()
