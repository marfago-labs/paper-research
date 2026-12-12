"""Tests for the pair evaluation. Run: python evals/dedup/test_evaluate.py"""

import contextlib
import io
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

import evaluate as ev

import graph


def side(name, aliases=(), ids=None, gold="g"):
    return {"gold": gold, "name": name, "aliases": list(aliases), "ids": ids or {}}


def pair(kind, label, existing, new, split="dev", **extra):
    row = {"kind": kind, "label": label, "type": "tool", "source": "wikidata", "split": split}
    return {**row, **extra, "existing": existing, "new": {k: v for k, v in new.items() if k != "aliases"}}


def describe_pair(row):
    return f"{row['existing']['name']} -> {row['new']['name']} ({row['kind']})"


def pairs():
    """One of each kind, with the outcome that graph.py gives each."""
    return [
        pair("same name", "different", side("Jing Chen", ids={"orcid": "1"}), side("Jing Chen", ids={"orcid": "2"})),
        pair("alias collision", "different", side("Jie S. Li", ["Jie Li"]), side("Jie Li")),
        pair("known alias", "same", side("Apache Airflow", ["Airflow"]), side("Airflow")),
        pair("look-alike", "different", side("Llama-3.2-1B"), side("Llama-3.2-1B-Instruct")),
        pair("look-alike", "different", side("Zorbit"), side("Quentra")),
        pair("similar name", "same", side("GPT-3"), side("GPT 3.5")),
        pair("messy", "same", side("Zorbit"), side("zorbit "), messy="case"),
        pair("dissimilar name", "same", side("Emotional Speech Database"), side("ESD")),
        pair("similar name", "same", side("Zorbit", ids={"github": "a/b"}), side("Zorbit Net", ids={"github": "A/B"})),
    ]


class Statistics(unittest.TestCase):
    def test_wilson_interval_and_cell(self):
        self.assertIsNone(ev.wilson(0, 0))
        low, high = ev.wilson(0, 5)
        self.assertEqual(low, 0.0)
        self.assertAlmostEqual(high, 0.4344, places=3)  # no errors in five still allows a large rate
        self.assertEqual(ev.wilson(5, 5)[1], 1.0)
        low, high = ev.wilson(50, 100)
        self.assertAlmostEqual(low, 0.4038, places=3)
        self.assertAlmostEqual(high, 0.5962, places=3)
        self.assertEqual(ev.cell(0, 0), "-")
        self.assertEqual(ev.cell(1, 4), "0.250 (0.046-0.699) 1/4")

    def test_kind_of_names_the_change_of_a_messy_pair(self):
        self.assertEqual(ev.kind_of({"kind": "messy", "messy": "dash"}), "messy: dash")
        self.assertEqual(ev.kind_of({"kind": "look-alike"}), "look-alike")


class Outcomes(unittest.TestCase):
    def prepared(self, existing, new, ids):
        one = pair("x", "same", existing, new)
        return ev.prepare(one, ids)

    def test_prepare_separates_what_decides_a_pair_from_the_settings(self):
        shared = self.prepared(side("A", ids={"github": "a/b"}), side("Other", ids={"github": "A/B"}), True)
        self.assertTrue(shared["strong"])  # a shared id is strong, whatever the names
        self.assertFalse(
            self.prepared(side("A", ids={"github": "a/b"}), side("Other", ids={"github": "a/b"}), False)["held"]
        )
        same = self.prepared(side("Jing Chen", ids={"orcid": "1"}), side("jing-chen", ids={"orcid": "2"}), True)
        self.assertEqual((same["strong"], same["held"]), (False, True))  # conflicting ids: asked, not refused
        self.assertTrue(self.prepared(side("Jing Chen"), side("Jing Chen"), False)["strong"])
        alias = self.prepared(side("Apache Airflow", ["Airflow"]), side("Airflow"), True)
        self.assertEqual((alias["strong"], alias["held"], alias["alias"]), (False, True, True))
        clash = self.prepared(side("X", ["Airflow"], {"orcid": "1"}), side("Airflow", ids={"orcid": "2"}), True)
        self.assertFalse(clash["alias"])  # the alias rule does not override conflicting ids
        none = self.prepared(side("Zorbit"), side("Quentra"), True)
        self.assertEqual((none["strong"], none["held"], none["alias"]), (False, False, False))
        self.assertEqual(graph.SIMILARITY, 0.5)  # the override is undone

    def test_outcome_by_threshold_and_alias_rule(self):
        near = {"strong": False, "held": False, "alias": False, "score": 0.6, "apart": set()}
        self.assertEqual([ev.outcome(near, t, "ask") for t in (0.5, 0.6, 0.7)], ["ask", "ask", "add"])
        alias = {"strong": False, "held": True, "alias": True, "score": 0.0, "apart": set()}
        self.assertEqual((ev.outcome(alias, 0.5, "ask"), ev.outcome(alias, 0.5, "refuse")), ("ask", "refuse"))
        held = {"strong": False, "held": True, "alias": False, "score": 0.0, "apart": set()}
        self.assertEqual(ev.outcome(held, 0.9, "refuse"), "ask")  # only an alias match is refused by the rule
        self.assertEqual(ev.outcome({**near, "strong": True}, 0.9, "ask"), "refuse")

    def test_the_override_is_undone_even_when_the_check_fails(self):
        with self.assertRaises(ZeroDivisionError):
            with ev.similarity_threshold(0.9):
                self.assertEqual(graph.SIMILARITY, 0.9)
                raise ZeroDivisionError
        self.assertEqual(graph.SIMILARITY, 0.5)


class Reports(unittest.TestCase):
    def test_rates_count_each_bad_outcome_over_the_pairs_it_can_happen_to(self):
        rows = pairs()
        outcomes = [ev.outcome(ev.prepare(row, False), 0.5, "ask") for row in rows]
        found = ev.rates(ev.tally(rows, outcomes, lambda row: "all")["all"])
        self.assertEqual(found["wrong merges"], (1, 4))  # the same-name pair, with names only
        self.assertEqual(found["needless asks"][1], 4)
        self.assertEqual(found["missed duplicates"][1], 5)

    def test_tables_have_a_row_per_kind_and_per_kind_and_type(self):
        rows = pairs()
        outcomes = ev.replay(rows, [(0.5, "ask", "none")])["names only"][(0.5, "ask", "none")]
        text = ev.table(ev.by_kind(rows, outcomes), "kind")
        self.assertIn("| alias collision | 1 | - | 0.000 (0.000-0.793) 0/1 | 1.000 (0.207-1.000) 1/1 |", text)
        self.assertIn("| messy: case | 1 |", text)
        self.assertIn("| look-alike / tool | 2 |", ev.table(ev.by_kind_and_type(rows, outcomes), "kind / type"))

    def test_the_ids_run_and_the_names_only_run_differ_on_ids(self):
        rows = pairs()[:1] + pairs()[-1:]
        results = ev.replay(rows, [(0.5, "ask", "none")])
        self.assertEqual(
            results["ids"][(0.5, "ask", "none")], ["ask", "refuse"]
        )  # orcids conflict; the same repository
        self.assertEqual(results["names only"][(0.5, "ask", "none")], ["refuse", "ask"])

    def test_changes_list_the_pairs_whose_outcome_changed(self):
        rows = pairs()
        settings = ev.settings_of([0.5], ["ask", "refuse"])
        results = ev.replay(rows, settings)["names only"]
        text = ev.report_changes(rows, results, "names only", settings[0], settings[1])
        self.assertIn("2 pairs changed", text)  # the alias pair and the alias collision
        self.assertIn("| known alias | same | ask | refuse | 1 | Apache Airflow -> Airflow |", text)
        same = ev.report_changes(rows, results, "names only", settings[0], settings[0])
        self.assertIn("0 pairs changed", same)
        self.assertTrue(same.endswith("None."))
        self.assertEqual(ev.settings_of([0.5, 0.6], ["ask"]), [(0.5, "ask", "both"), (0.6, "ask", "both")])

    def test_build_report_covers_every_run_and_setting(self):
        settings = ev.settings_of([0.5, 0.6], ["ask"])
        text, data = ev.build_report(pairs(), settings, "dev")
        for expected in (
            "## Duplicate detection, dev split",
            "### ids, threshold 0.5, alias rule ask, apart both",
            "### names only, threshold 0.6, alias rule ask, apart both",
            "threshold 0.5, alias rule ask, apart both to threshold 0.6",
        ):
            self.assertIn(expected, text)
        self.assertEqual(data["pairs"], 9)
        self.assertEqual(
            sorted(data["settings"]["ids, threshold 0.5, alias rule ask, apart both"]["alias collision"]),
            ["missed duplicates", "needless asks", "wrong merges"],
        )


class Sweep(unittest.TestCase):
    def points(self, missed):
        return [{"threshold": t, "missed": m, "needless": (0, 1)} for t, m in missed]

    def test_curve_covers_the_sweep_and_counts_only_its_kinds(self):
        rows = pairs()
        found = ev.curve(rows, [ev.prepare(row, False) for row in rows])
        self.assertEqual([point["threshold"] for point in found], ev.SWEEP)
        self.assertEqual(ev.SWEEP[0], 0.3)
        self.assertEqual(ev.SWEEP[-1], 0.9)
        self.assertEqual(found[0]["missed"][1], 2)  # similar-name pairs
        self.assertEqual(found[0]["needless"][1], 2)  # look-alike pairs

    def test_choose_takes_the_highest_threshold_within_the_limit(self):
        points = self.points([(0.3, (0, 100)), (0.4, (4, 100)), (0.5, (6, 100)), (0.6, (0, 0))])
        self.assertEqual(ev.choose(points, 0.05), 0.4)  # a threshold with no pairs to count is not chosen
        self.assertIsNone(ev.choose(self.points([(0.3, (50, 100))]), 0.05))
        self.assertIsNone(ev.choose([], 0.05))

    def test_sweep_report_says_which_threshold_dev_chose(self):
        rows = pairs()
        text, data = ev.sweep_report({"dev": rows, "test": rows}, 1.0)
        self.assertIn("### Threshold sweep, dev, names only", text)
        self.assertIn("### Threshold sweep, test, names only", text)
        self.assertEqual(data["chosen on dev"], 0.9)
        self.assertIn("is 0.90.", text)
        self.assertIn("(chosen on dev)", text)
        text, data = ev.sweep_report({"dev": rows}, -1.0)  # a limit nothing can meet
        self.assertIn("is none of them.", text)
        self.assertIsNone(data["chosen on dev"])
        text, data = ev.sweep_report({"test": rows}, 0.05)  # without dev there is nothing to choose from
        self.assertIsNone(data["chosen on dev"])


class Running(unittest.TestCase):
    def folder(self):
        folder = Path(tempfile.mkdtemp())
        rows = pairs() + [{**row, "split": "test"} for row in pairs()[:3]]
        (folder / "pairs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows) + "\n", encoding="utf-8")
        return folder

    def run_main(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            code = ev.main([str(a) for a in args])
        return code, printed.getvalue()

    def test_main_reports_one_split_and_writes_the_summary_and_json(self):
        folder = self.folder()
        code, printed = self.run_main(
            "--pairs",
            folder / "pairs.jsonl",
            "--summary",
            folder / "s.md",
            "--json",
            folder / "r.json",
            "--sweep",
            "--threshold",
            0.5,
            0.6,
        )
        self.assertEqual(code, 0)
        self.assertIn("9 pairs.", printed)
        self.assertEqual((folder / "s.md").read_text(encoding="utf-8").strip(), printed.strip())
        data = json.loads((folder / "r.json").read_text(encoding="utf-8"))
        self.assertEqual((data["split"], data["pairs"]), ("dev", 9))
        self.assertIn("chosen on dev", data["sweep"])
        code, printed = self.run_main("--pairs", folder / "pairs.jsonl", "--split", "test")
        self.assertIn("3 pairs.", printed)
        self.assertNotIn("sweep", printed)

    def test_main_uses_the_current_threshold_by_default_and_says_when_pairs_are_missing(self):
        folder = self.folder()
        _, printed = self.run_main("--pairs", folder / "pairs.jsonl")
        self.assertIn(f"threshold {graph.SIMILARITY}, alias rule ask, apart both", printed)
        with contextlib.redirect_stderr(io.StringIO()) as said:
            code = ev.main(["--pairs", str(folder / "none.jsonl")])
        self.assertEqual(code, 2)
        self.assertIn("no pairs at", said.getvalue())

    def test_strict_fails_only_when_a_known_alias_or_messy_pair_is_added_as_new(self):
        folder = self.folder()
        file = folder / "pairs.jsonl"
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertEqual(self.run_main("--pairs", file, "--strict")[0], 0)
        self.assertEqual(said.getvalue(), "")
        # A messy pair whose two names share nothing: the check can't find it, so it is added as a new entity.
        missed = pair("messy", "same", side("Zorbit"), side("Quentra"), messy="case")
        file.write_text(json.dumps(missed) + "\n", encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()) as said:
            code, printed = self.run_main("--pairs", file, "--strict")
            self.assertEqual(self.run_main("--pairs", file)[0], 0)  # without --strict it only reports
        self.assertEqual(code, 1)
        lines = said.getvalue().splitlines()
        self.assertEqual(len(lines), 2)  # once for each run, with ids and with names only
        self.assertIn(
            "missed: ids, threshold 0.5, alias rule ask, apart both: Zorbit -> Quentra (messy: case)", lines[0]
        )
        self.assertIn("missed: names only, ", lines[1])
        self.assertIn("1 pairs.", printed)

    def test_the_known_alias_and_messy_pairs_of_the_committed_set_are_all_found(self):
        for split in ("dev", "test"):
            with self.subTest(split):
                pairs_of_split = [row for row in ev.load_pairs(ev.PAIRS) if row["split"] == split]
                settings = ev.settings_of([graph.SIMILARITY], ev.ALIAS_RULES)
                self.assertEqual(ev.missed_sure(pairs_of_split, ev.replay(pairs_of_split, settings)), [])

    def test_the_console_is_set_to_utf_8_so_a_name_it_cannot_hold_can_be_written(self):
        for stream_name in ("stdout", "stderr"):
            with self.subTest(stream_name):
                raw = io.BytesIO()
                console = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
                with mock.patch.object(sys, stream_name, console):
                    ev.use_utf_8()
                    print("岭 Li", file=console)
                    console.flush()
                self.assertEqual(raw.getvalue().decode("utf-8").strip(), "岭 Li")

    def test_a_stream_that_cannot_change_its_encoding_is_left_alone(self):
        with mock.patch.object(sys, "stdout", io.StringIO()), mock.patch.object(sys, "stderr", io.StringIO()):
            ev.use_utf_8()  # a StringIO has no reconfigure; nothing is raised

    def test_calling_main_leaves_the_encoding_of_the_runners_streams_alone(self):
        folder = self.folder()
        raw = io.BytesIO()
        console = io.TextIOWrapper(raw, encoding="cp1252")
        with mock.patch.object(sys, "stdout", console), mock.patch.object(sys, "stderr", io.StringIO()):
            ev.main(["--pairs", str(folder / "pairs.jsonl")])
        self.assertEqual(console.encoding, "cp1252")

    def test_run_as_a_script_on_a_console_that_cannot_hold_a_name_it_still_prints_it(self):
        folder = self.folder()
        file = folder / "pairs.jsonl"
        wide = pair("look-alike", "different", side("岭 Li"), side("岭 Lin"))
        file.write_text(json.dumps(wide, ensure_ascii=False) + "\n", encoding="utf-8")
        done = subprocess.run(
            [
                sys.executable,
                ev.__file__,
                "--pairs",
                str(file),
                "--alias-rule",
                "ask",
                "refuse",
                "--threshold",
                "0.5",
                "0.9",
            ],
            capture_output=True,
            env={**os.environ, "PYTHONIOENCODING": "cp1252"},  # what a default Windows console gives
        )
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        self.assertIn("岭 Li -> 岭 Lin".encode(), done.stdout)

    def test_a_damaged_pairs_file_stops_with_a_message_that_names_the_line(self):
        good = json.dumps(pair("look-alike", "different", side("A"), side("B")))
        damaged = {
            "not JSON": ("{not json", "line 2: Expecting property name"),
            "not an object": ("[1]", "line 2: not an object"),
            "no label": (json.dumps({"kind": "same name"}), "line 2: no 'label'"),
            "a messy pair without its change": (
                json.dumps(pair("messy", "same", side("A"), side("B"))),
                "line 2: a messy pair needs 'messy'",
            ),
            "a side without a name": (
                json.dumps({**pair("look-alike", "different", side("A"), side("B")), "new": {"gold": "g"}}),
                "line 2: 'new' has no name",
            ),
            "a side that is not an object": (
                json.dumps({**pair("look-alike", "different", side("A"), side("B")), "existing": "A"}),
                "line 2: 'existing' has no name",
            ),
        }
        folder = self.folder()
        for case, (line, message) in damaged.items():
            with self.subTest(case):
                file = folder / "damaged.jsonl"
                file.write_text(good + "\n" + line + "\n", encoding="utf-8")
                with contextlib.redirect_stderr(io.StringIO()) as said:
                    code, printed = self.run_main("--pairs", file, "--strict")
                self.assertEqual((code, printed), (2, ""))
                self.assertIn(f"can't use the pairs at {file}: {message}", said.getvalue())
                self.assertNotIn("Traceback", said.getvalue())

    def test_blank_lines_in_the_pairs_file_are_skipped_and_an_empty_file_gives_an_empty_report(self):
        folder = self.folder()
        file = folder / "blank.jsonl"
        file.write_text("\n  \n", encoding="utf-8")
        self.assertEqual(ev.load_pairs(file), [])
        code, printed = self.run_main("--pairs", file, "--sweep", "--strict")
        self.assertEqual(code, 0)
        self.assertIn("0 pairs.", printed)
        self.assertIn("none of them", printed)

    def test_strict_is_not_vacuous_on_the_committed_pairs(self):
        # At threshold 0.9 similarity no longer holds a messy name, so the committed pairs fail it, and only those.
        dev = [row for row in ev.load_pairs(ev.PAIRS) if row["split"] == "dev"]
        found = ev.missed_sure(dev, ev.replay(dev, ev.settings_of([0.9], ["ask"])))
        self.assertGreater(len(found), 0)
        self.assertEqual({pair_["kind"] for _, _, pair_ in found} - set(ev.SURE), set())
        self.assertEqual({run for run, _, _ in found}, set(ev.RUNS))

    def test_the_default_reads_the_generated_pairs_and_the_hand_written_ones(self):
        self.assertEqual(ev.parse_args([]).pairs, [str(ev.PAIRS), str(ev.HAND)])
        everything = ev.loaded(ev.parse_args([]).pairs)
        kinds = {row["kind"] for row in everything}
        self.assertTrue({"hand look-alike", "two profiles", "messy", "similar name"} <= kinds)
        self.assertEqual(len(everything), len(ev.load_pairs(ev.PAIRS)) + len(ev.load_pairs(ev.HAND)))

    def test_several_pairs_files_are_read_in_order_and_the_first_unusable_one_is_named(self):
        folder = self.folder()
        good = folder / "pairs.jsonl"
        damaged = folder / "damaged.jsonl"
        damaged.write_text("{not json\n", encoding="utf-8")
        rows = ev.load_pairs(good)
        self.assertEqual(ev.loaded([good, good]), rows + rows)
        for second, message in ((folder / "none.jsonl", f"no pairs at {folder / 'none.jsonl'}"), (damaged, "line 1")):
            with self.subTest(message), contextlib.redirect_stderr(io.StringIO()) as said:
                self.assertIsNone(ev.loaded([good, second]))
                self.assertIn(message, said.getvalue())
                self.assertEqual(said.getvalue().count("\n"), 1)

    def test_the_hand_written_pairs_are_complete_and_labelled_as_their_kind_says(self):
        rows = ev.load_pairs(ev.HAND)
        labels = {
            "hand look-alike": "different",
            "sibling": "different",
            "two profiles": "same",
            "version spelling": "same",
            "id spelling": "same",
            "two ids": "same",
            "shared id": "same",
        }
        self.assertEqual({row["kind"] for row in rows}, set(labels))
        for row in rows:
            self.assertEqual(row["label"], labels[row["kind"]], describe_pair(row))
            self.assertIn(row["split"], ("dev", "test"))
        for split in ("dev", "test"):
            self.assertEqual({row["kind"] for row in rows if row["split"] == split}, set(labels), split)

    def test_no_name_of_the_hand_written_pairs_is_in_pairs_of_both_splits(self):
        sides = {}
        for row in ev.load_pairs(ev.HAND):
            for side in ("existing", "new"):
                sides.setdefault((row["type"], graph.loose(row[side]["name"])), set()).add(row["split"])
        self.assertEqual([name for name, splits in sides.items() if len(splits) > 1], [])

    def test_every_hand_written_author_has_a_semantic_scholar_id_and_each_pair_has_two_that_differ(self):
        kinds = ("hand look-alike", "two profiles")
        authors = [row for row in ev.load_pairs(ev.HAND) if row["type"] == "author" and row["kind"] in kinds]
        self.assertGreaterEqual(len(authors), 30)
        for row in authors:
            ids = (row["existing"]["ids"].get("s2"), row["new"]["ids"].get("s2"))
            self.assertTrue(all(ids) and ids[0] != ids[1], describe_pair(row))
            self.assertEqual(
                graph.conflicting_ids(
                    ev.entity(row["existing"], "author", "e", True), ev.entity(row["new"], "author", "n", True)
                ),
                ["s2"],
            )

    def test_the_two_profile_pairs_are_the_same_person_with_a_similar_name_that_is_not_the_same_name(self):
        for row in ev.load_pairs(ev.HAND):
            if row["kind"] == "two profiles":
                with self.subTest(describe_pair(row)):
                    self.assertGreaterEqual(graph.similarity(row["existing"]["name"], row["new"]["name"]), 0.5)

    def test_each_hand_look_alike_pair_is_one_the_check_holds_for_a_decision(self):
        rows = [row for row in ev.load_pairs(ev.HAND) if row["kind"] == "hand look-alike"]
        settings = ev.settings_of([graph.SIMILARITY], ["ask"])
        found = ev.by_kind(rows, ev.replay(rows, settings)["names only"][settings[0]])
        self.assertEqual(set(found["hand look-alike"]), {("different", "ask")})
        self.assertEqual(sum(found["hand look-alike"].values()), len(rows))

    def test_the_hand_written_kinds_are_rows_of_their_own_and_leave_the_other_figures_alone(self):
        generated = [row for row in ev.load_pairs(ev.PAIRS) if row["split"] == "dev"]
        every = [row for row in ev.loaded([ev.PAIRS, ev.HAND]) if row["split"] == "dev"]
        settings = ev.settings_of([graph.SIMILARITY], ["ask"])
        before = ev.by_kind(generated, ev.replay(generated, settings)["names only"][settings[0]])
        after = ev.by_kind(every, ev.replay(every, settings)["names only"][settings[0]])
        for kind, counts in before.items():
            self.assertEqual(after[kind], counts, kind)
        self.assertEqual(
            set(after) - set(before),
            {"hand look-alike", "sibling", "two profiles", "version spelling", "id spelling", "two ids", "shared id"},
        )

    def outcomes_of(self, kind, apart):
        rows = [row for row in ev.load_pairs(ev.HAND) if row["kind"] == kind]
        settings = ev.settings_of([graph.SIMILARITY], ["ask"], [apart])
        return {
            run: Counter(found)
            for run, found in ((run, ev.replay(rows, settings)[run][settings[0]]) for run in ev.RUNS)
        }

    def test_sibling_sizes_and_versions_are_asked_today_and_let_through_by_the_versions_rule(self):
        self.assertEqual(self.outcomes_of("sibling", "none")["names only"], Counter(ask=15))
        for apart in ("versions", "both"):
            for run, found in self.outcomes_of("sibling", apart).items():
                self.assertEqual(found, Counter(add=15), (apart, run))
        for run, found in self.outcomes_of("sibling", "ids").items():
            self.assertEqual(found, Counter(ask=15), run)

    def test_no_rule_lets_the_same_thing_in_another_spelling_through_without_asking(self):
        # The cost of a rule is a real duplicate added as new, so these must stay asked or refused under every setting.
        for kind in ("version spelling", "id spelling", "shared id"):
            for apart in ev.APART:
                for run, found in self.outcomes_of(kind, apart).items():
                    self.assertEqual(found["add"], 0, (kind, apart, run))

    def test_the_cost_of_the_ids_rule_is_the_same_thing_under_ids_that_differ(self):
        self.assertEqual(self.outcomes_of("two ids", "none")["ids"]["add"], 0)
        self.assertEqual(self.outcomes_of("two ids", "versions")["ids"]["add"], 0)
        self.assertGreater(self.outcomes_of("two ids", "ids")["ids"]["add"], 0)
        # With names only there are no ids to conflict, so the rule changes nothing.
        self.assertEqual(self.outcomes_of("two ids", "ids")["names only"]["add"], 0)

    def test_the_committed_pairs_load(self):
        found = ev.load_pairs(ev.PAIRS)
        self.assertEqual({row["split"] for row in found}, {"dev", "test"})

    def test_runs_as_a_script(self):
        folder = self.folder()
        argv = ["evaluate.py", "--pairs", str(folder / "pairs.jsonl")]
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                runpy.run_path(str(Path(ev.__file__)), run_name="__main__")
        self.assertEqual(raised.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
