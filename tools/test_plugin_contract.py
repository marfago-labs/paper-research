"""Offline checks that the plugin's files agree with each other. Run: python tools/test_plugin_contract.py

The skills, rules, manifests, docs, and scripts are written apart but promise things about each other: a skill
names a script that must exist, the docs describe the relation rules the graph enforces, the README promises
which hosts the scripts talk to. These tests catch a change to one side that leaves the other behind.
"""

import ast
import json
import re
import subprocess
import sys
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"
sys.path.insert(0, str(SKILLS / "graph" / "scripts"))
sys.path.insert(0, str(SKILLS / "arxiv" / "scripts"))
sys.path.insert(0, str(SKILLS / "scholar" / "scripts"))

import arxiv  # noqa: E402
import graph  # noqa: E402
import s2  # noqa: E402

SKILL_FOLDERS = sorted(path for path in SKILLS.iterdir() if path.is_dir())
SCRIPTS = [path for path in SKILLS.glob("*/scripts/*.py") if not path.name.startswith("test_")]
RULES = (SKILLS / "init" / "templates" / "rules.md").read_text(encoding="utf-8")
PAPER_RULE_LEAD = "- **Paper lists:** whenever you list papers to the user, "
# The hosts the README promises the scripts talk to, and the XML namespaces the arXiv feed declares.
HOSTS = {
    "arxiv.org",
    "export.arxiv.org",
    "www.arxiv.org",
    "api.semanticscholar.org",
    "www.semanticscholar.org",
    "huggingface.co",
    "doi.org",
    "dx.doi.org",
    "www.w3.org",
    "purl.org",
    "a9.com",
}


def read(path):
    return path.read_text(encoding="utf-8")


def front_matter(path):
    match = re.match(r"---\n(.*?)\n---\n", read(path), re.S)
    assert match, f"{path} has no front matter"
    return dict(line.split(": ", 1) for line in match.group(1).splitlines() if ": " in line)


def imported_modules(path):
    """The top-level name of every module a file imports absolutely."""
    for node in ast.walk(ast.parse(read(path))):
        if isinstance(node, ast.Import):
            yield from (alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node.module.split(".")[0]


def heading_slugs(path):
    """The anchors GitHub makes for a file's headings."""
    slugs = set()
    for heading in re.findall(r"^#{1,6} (.+)$", read(path), re.M):
        text = re.sub(r"[`*_]", "", heading).strip().lower()
        slugs.add(re.sub(r"\s", "-", re.sub(r"[^\w\s-]", "", text)))
    return slugs


def local_links(doc):
    """Each link in a document that points inside the repository."""
    for target in re.findall(r"\]\(([^)\s]+)\)", read(doc)):
        if not re.match(r"[a-z]+://|mailto:", target):
            yield target


def documented_types(cell):
    """The entity types a docs cell names: a list of types, "a work", or "any type"."""
    if cell.startswith("a work"):
        return graph.WORKS
    if cell.startswith("any type"):
        return graph.ENTITY_TYPES
    return {name.strip() for name in cell.split(",")}


def help_text(script):
    done = subprocess.run([sys.executable, str(script), "--help"], capture_output=True, text=True, check=True)
    return done.stdout


SCHEMA = ROOT / "docs" / "graph-schema.md"
# How the schema doc names the types of fields.
FIELD_TYPE_NAMES = {"text": str, "list of text": list, "object": dict, "whole number": int}


def schema_table(*headings):
    """The rows of the first table under these headings of the graph schema, in order, as lists of cells."""
    text, start = read(SCHEMA), 0
    for heading in headings:
        start = text.index(f"\n{heading}\n", start) + 1
    start = text.index("\n|", start) + 1
    rows = text[start : text.index("\n\n", start)].splitlines()[2:]
    return [[cell.strip() for cell in row.strip("|").split("|")] for row in rows]


def code(cell):
    """The first name in backticks in a cell."""
    match = re.match(r"`([^`]+)`", cell)
    assert match, f"no name in backticks: {cell!r}"
    return match.group(1)


def field_type(cell):
    """The Python type of a documented field type, such as "list of text" or "date, `YYYY-MM-DD`"."""
    return FIELD_TYPE_NAMES["text" if cell.startswith("date") else cell]


class Skills(unittest.TestCase):
    def test_every_skill_is_named_after_its_folder_and_says_when_to_use_it(self):
        for folder in SKILL_FOLDERS:
            with self.subTest(folder.name):
                meta = front_matter(folder / "SKILL.md")
                self.assertEqual(meta.get("name"), folder.name)
                description = meta.get("description", "")
                self.assertTrue("Use when" in description or "Use after" in description, description)
                self.assertTrue(20 < len(description) <= 1024, len(description))

    def test_every_script_a_skill_refers_to_exists(self):
        seen = 0
        for folder in SKILL_FOLDERS:
            for skill, script in re.findall(r"<skills>/(\w+)/scripts/([\w.]+)", read(folder / "SKILL.md")):
                seen += 1
                self.assertTrue((SKILLS / skill / "scripts" / script).is_file(), f"{folder.name}: {skill}/{script}")
        self.assertGreaterEqual(seen, 5)

    def test_every_skill_that_lists_papers_carries_the_paper_list_rule_word_for_word(self):
        # The rules may not be loaded yet, so each skill that shows papers carries the whole rule, not just the
        # column names: with only the names, Claude filled in the ID, Citations, and Note columns its own way.
        lines = [line for line in RULES.splitlines() if line.startswith(PAPER_RULE_LEAD)]
        self.assertEqual(len(lines), 1, "the rules must state the paper-list rule once, on one line")
        rule = lines[0][len(PAPER_RULE_LEAD) :]
        self.assertIn("`Published | Title | ID | Citations | Topic | Note`", rule)
        # A skill that shows the table carries the rule, so a new skill that lists papers is checked too.
        listing = [folder.name for folder in SKILL_FOLDERS if "Published | Title | ID" in read(folder / "SKILL.md")]
        self.assertGreaterEqual(len(listing), 4, listing)
        for skill in listing:
            self.assertIn(rule, read(SKILLS / skill / "SKILL.md"), skill)

    def test_the_graph_skill_answers_questions_about_the_reading_from_the_graph_first(self):
        text = read(SKILLS / "graph" / "SKILL.md")
        self.assertIn("from the graph before the web or memory, with `list`, `search` and `neighbours`", text)
        self.assertIn("`list [--type <type>] [--paper <paper>] [--all]`", text)

    def test_the_skills_that_add_entities_say_a_link_can_be_repeated_with_its_own_source_and_status(self):
        for skill in ("graph", "read"):
            text = read(SKILLS / skill / "SKILL.md")
            self.assertIn("`--link-to` or `--link-from`", text, skill)
            self.assertIn("in the order the links are given", text, skill)
            self.assertNotIn("applies to all of them", text, skill)


class UserFactsWording(unittest.TestCase):
    def test_a_preference_or_way_of_working_is_logged_whatever_the_topic(self):
        # Only questions about the plugin itself may be skipped. A preference stated in a session on any other
        # topic, debugging or testing the plugin included, must still be logged.
        rule = next(line for line in RULES.splitlines() if line.startswith("- **Stated or observed fact:**"))
        self.assertIn("always logged, whatever the topic", rule)
        self.assertNotIn("not workspace setup questions", rule)
        template = read(SKILLS / "init" / "templates" / "research" / "user-facts.md")
        self.assertIn("A preference or way of working is logged whatever the topic.", template)


class Manifests(unittest.TestCase):
    def test_the_manifests_are_valid_and_agree_on_the_plugin_name(self):
        plugin = json.loads(read(ROOT / ".claude-plugin" / "plugin.json"))
        market = json.loads(read(ROOT / ".claude-plugin" / "marketplace.json"))
        self.assertEqual(plugin["name"], "paper-research")
        self.assertEqual(market["plugins"][0]["name"], plugin["name"])
        self.assertRegex(plugin["version"], r"^\d+\.\d+\.\d+$")
        self.assertEqual(plugin["license"], "Apache-2.0")

    def test_the_manifest_declares_the_hosts_the_scripts_contact(self):
        # Only the scripts' hosts: Claude reaches GitHub and Hugging Face with its own fetch tool, and the security
        # page's sandbox denies them to shell commands on purpose.
        scripts = arxiv.ALLOWED_HOSTS | {urllib.parse.urlsplit(s2.API_ROOT).hostname}
        hosts = json.loads(read(ROOT / ".claude-plugin" / "plugin.json"))["network"]["hosts"]
        self.assertEqual(set(hosts), scripts)
        self.assertEqual(len(hosts), len(scripts))


class Scripts(unittest.TestCase):
    @unittest.skipUnless(hasattr(sys, "stdlib_module_names"), "needs Python 3.10 or later")
    def test_the_scripts_import_only_the_standard_library(self):
        siblings = {path.stem for path in SKILLS.glob("*/scripts/*.py")}
        for path in SCRIPTS:
            for top in imported_modules(path):
                self.assertTrue(top in sys.stdlib_module_names or top in siblings, f"{path.name} imports {top}")

    def test_the_scripts_name_only_the_hosts_the_readme_promises(self):
        for path in SCRIPTS:
            for host in re.findall(r"https?://([A-Za-z0-9.-]+)", read(path)):
                self.assertIn(host, HOSTS, path.name)

    def test_the_recap_page_loads_only_files_shipped_next_to_it(self):
        folder = SKILLS / "recap" / "page"
        sources = re.findall(r'<script src="([^"]+)"', read(folder / "recap.html"))
        self.assertTrue(sources)
        for source in sources:
            self.assertNotRegex(source, r"^(https?:)?//")
            self.assertTrue((folder / source).is_file() or source == "recap-data.js", source)


def codes(text):
    return re.findall(r"`([a-z-]+)`", text)


def named_statuses(text):
    """The paper statuses a skill names: "status to `x`", "status other than `x`", "with status `x`",
    "the status `x` means", or "mark its row `x`"."""
    pattern = (
        r"status(?: in `research/papers\.md`)? (?:to|other than) `([a-z-]+)`"
        r"|with status `([a-z-]+)`|[Tt]he status `([a-z-]+)` means|mark its row `([a-z-]+)`"
    )
    return [next(group for group in match if group) for match in re.findall(pattern, text)]


class PaperStatuses(unittest.TestCase):
    """A paper's status in papers.md is named in the template, the docs, the recap page, and the skills that set it."""

    def setUp(self):
        template = read(SKILLS / "init" / "templates" / "research" / "papers.md")
        line = re.search(r"^- \*\*Status:\*\* (.+)$", template, re.M)
        assert line, "the papers.md template lists no statuses"
        self.statuses = codes(line.group(1))

    def test_the_template_the_docs_and_the_recap_page_list_the_same_statuses(self):
        self.assertGreaterEqual(len(self.statuses), 6, self.statuses)
        row = re.search(r"^\| Status \| (.+) \|$", read(ROOT / "docs" / "workspace.md"), re.M)
        assert row, "docs/workspace.md has no Status row"
        self.assertEqual(codes(row.group(1)), self.statuses)
        order = re.search(r"const STATUS_ORDER = \[(.*?)\];", read(SKILLS / "recap" / "page" / "recap-lib.js"))
        assert order, "recap-lib.js has no STATUS_ORDER"
        self.assertEqual(sorted(re.findall(r'"([a-z-]+)"', order.group(1))), sorted(self.statuses))

    def test_every_status_a_skill_or_the_recap_page_names_is_one_the_template_lists(self):
        named = [(folder.name, s) for folder in SKILL_FOLDERS for s in named_statuses(read(folder / "SKILL.md"))]
        # A skim and a deep read end in different sections, so each must say when a paper is done and when partial.
        sections = re.split(r"^## ", read(SKILLS / "read" / "SKILL.md"), flags=re.M)
        for heading in ("Skim", "Finish"):
            (section,) = [s for s in sections if s.startswith(heading + "\n")]
            for status in ("done", "partial"):
                self.assertIn(status, named_statuses(section), f"the read skill's {heading} section")
        # The add skill gives each new link a route, its first status, as a list of `status`: meaning.
        add = read(SKILLS / "add" / "SKILL.md")
        routes = add[add.index("give each link a route:") :].split("\n4. ", 1)[0]
        named += [("add", route) for route in re.findall(r"^\s*- `([a-z-]+)`:", routes, re.M)]
        page = read(SKILLS / "recap" / "page" / "recap-lib.js")
        named += [("recap-lib.js", s) for s in re.findall(r'\b(?:p|paper)\.status === "([a-z-]+)"', page)]
        self.assertGreaterEqual(len(named), 10, named)
        for where, status in named:
            self.assertIn(status, self.statuses, where)


class ReadSkillStatus(unittest.TestCase):
    """What the read skill says decides the status a paper gets, so the places that state it must agree."""

    def test_every_place_that_defines_done_says_the_whole_text_and_the_appendices(self):
        for where in (
            SKILLS / "init" / "templates" / "research" / "papers.md",
            ROOT / "docs" / "workspace.md",
        ):
            definition = re.search(r"`done` \(([^)]*)\)", read(where))
            if definition is None:
                self.fail(f"{where.name} doesn't define done")
            self.assertIn("whole text", definition.group(1), where.name)
            self.assertIn("appendices", definition.group(1), where.name)

    def test_a_skim_of_the_whole_text_says_so_in_its_summary(self):
        text = read(SKILLS / "read" / "SKILL.md")
        sections = re.split(r"^## ", text, flags=re.M)
        (skim,) = [s for s in sections if s.startswith("Skim\n")]
        self.assertIn('"Skimmed" in the summary', skim)

    def test_not_searched_needs_something_that_stopped_the_search(self):
        text = read(SKILLS / "read" / "SKILL.md")
        (line,) = [s for s in text.splitlines() if '"not searched"' in s]
        self.assertIn("stopped the search", line)
        self.assertIn("skip", line)


class ReadSkillExtraction(unittest.TestCase):
    """The read skill ends an extraction with a comparison against the paper, before the report."""

    def test_the_comparison_comes_before_the_final_check_and_the_report(self):
        text = read(SKILLS / "read" / "SKILL.md")
        steps = re.findall(r"^\d+\. \*\*([^:*]+):", text.split("## Extract into the graph")[1], re.M)
        self.assertEqual(steps[-3:], ["Compare with the paper", "Check", "Report"])

    def test_the_comparison_names_what_to_compare_and_keeps_each_model_version_apart(self):
        text = read(SKILLS / "read" / "SKILL.md")
        (step,) = [s for s in text.splitlines() if s.startswith("6. **Compare with the paper:**")]
        for word in (
            "baselines",
            "judge",
            "tools",
            "datasets",
            "contributions",
            "neighbours",
            "each version of a model",
            "compared-with",
        ):
            self.assertIn(word, step)

    def test_the_report_says_what_the_comparison_added(self):
        text = read(SKILLS / "read" / "SKILL.md")
        (step,) = [s for s in text.splitlines() if s.startswith("8. **Report:**")]
        self.assertIn("what the comparison added", step)

    def test_the_report_names_the_new_entities_by_type_and_cuts_a_long_group(self):
        text = read(SKILLS / "read" / "SKILL.md")
        (step,) = [s for s in text.splitlines() if s.startswith("8. **Report:**")]
        for words in (
            "first name the new entities other than authors, grouped by type, one line per type",
            "the authors as a count, such as `authors: 22 new`",
            "more than 8 short with `... and 12 more`",
            "`graph.py list --paper <paper> --type <type>` shows a group in full",
        ):
            self.assertIn(words, step)
        self.assertNotIn("how many entities were added", step)


class ArxivSkillSearchExamples(unittest.TestCase):
    """The skill's `OR` examples and the script's hint have to work: `OR` joins alternatives only in field syntax."""

    SKILL = (SKILLS / "arxiv" / "SKILL.md").read_text(encoding="utf-8")
    QUERIES = re.findall(r"arxiv\.py search (?:\"([^\"]*)\"|'([^']*)')", SKILL)

    def test_every_example_that_joins_alternatives_with_or_is_in_field_syntax(self):
        joined = [a or b for a, b in self.QUERIES if " OR " in (a or b)]
        self.assertTrue(joined, "the skill has no OR example")
        for query in joined:
            with self.subTest(query):
                self.assertFalse(arxiv.is_plain(query), "as plain words, OR is one more required word")

    def test_the_example_in_the_scripts_hint_is_one_the_skill_shows(self):
        found = re.search(r"field syntax: (.+)\.$", arxiv.NO_RESULTS_HINT)
        assert found, "the hint shows no example"
        example = found.group(1)
        self.assertFalse(arxiv.is_plain(example))
        self.assertIn(example, self.SKILL)


class ArxivRefusalWording(unittest.TestCase):
    """What the skills and the troubleshooting page say about an arXiv refusal agrees with what the script does."""

    ARXIV = (SKILLS / "arxiv" / "SKILL.md").read_text(encoding="utf-8")
    SCHOLAR = (SKILLS / "scholar" / "SKILL.md").read_text(encoding="utf-8")
    TROUBLE = (ROOT / "docs" / "troubleshooting.md").read_text(encoding="utf-8")

    def test_the_skill_and_the_page_give_the_wait_the_script_uses(self):
        minutes = f"{arxiv.REFUSAL_SECONDS // 60} minutes"
        for name, text in (("the arxiv skill", self.ARXIV), ("the troubleshooting page", self.TROUBLE)):
            self.assertIn(minutes, text, name)

    def test_the_skill_names_the_hosts_the_script_keeps_apart(self):
        rule = next(line for line in self.ARXIV.splitlines() if line.startswith("- **If arXiv refuses"))
        for name in (
            "403 or 429",
            "export.arxiv.org",
            "arxiv.org",
            "User-Agent",
            "retry in a loop",
            "any workspace",
            "doubling",
        ):
            self.assertIn(name, rule)
        self.assertEqual(arxiv.REFUSAL_CODES, {403, 429})

    def test_the_scholar_skill_does_not_send_claude_to_arxiv_while_arxiv_is_refusing(self):
        rule = next(line for line in self.SCHOLAR.splitlines() if line.startswith("- **If `search` returns 429:**"))
        self.assertIn("unless the `arxiv` skill's commands are refusing too", rule)
        self.assertIn("stop and tell the user", rule)


class Docs(unittest.TestCase):
    def test_every_link_in_the_docs_points_to_a_file_and_heading_that_exist(self):
        checked = 0
        for doc in [ROOT / "README.md", ROOT / "CONTRIBUTING.md", *sorted((ROOT / "docs").glob("*.md"))]:
            for target in local_links(doc):
                path, _, anchor = target.partition("#")
                destination = (doc.parent / path).resolve() if path else doc
                self.assertTrue(destination.exists(), f"{doc.name} links to {target}, which does not exist")
                if anchor:
                    self.assertIn(anchor, heading_slugs(destination), f"{doc.name} links to {target}")
                checked += 1
        self.assertGreaterEqual(checked, 30)

    def test_the_docs_describe_every_skill(self):
        text = read(ROOT / "docs" / "skills.md")
        for folder in SKILL_FOLDERS:
            pattern = rf"^## .*(?<![A-Za-z0-9_]){folder.name}(?![A-Za-z0-9_])"
            self.assertRegex(text, re.compile(pattern, re.M), folder.name)

    def test_the_command_reference_lists_every_command_and_option(self):
        reference = read(ROOT / "docs" / "reference.md")
        for script in ("graph/scripts/graph.py", "arxiv/scripts/arxiv.py", "scholar/scripts/s2.py"):
            listed = re.search(r"\{([a-z,-]+)\}", help_text(SKILLS / script))
            assert listed, f"{script} --help lists no commands"
            commands = listed.group(1).split(",")
            for command in commands:
                self.assertTrue(f"`{command} " in reference or f"`{command}`" in reference, f"{script}: {command}")
        for option in re.findall(r"(--[a-z-]+)", help_text(SKILLS / "init" / "scripts" / "init.py")):
            if option != "--help":
                self.assertIn(option, reference, f"init {option}")


class GraphSchema(unittest.TestCase):
    """docs/graph-schema.md describes the graph exactly: each table matches the constants graph.py enforces."""

    def test_the_entity_types_are_the_ones_the_graph_knows(self):
        rows = schema_table("### Entity types")
        self.assertEqual({code(row[0]) for row in rows}, graph.ENTITY_TYPES)
        for kind, _, example in rows:
            self.assertTrue(code(example).startswith(code(kind) + ":"), example)

    def test_the_entity_fields_have_the_types_and_requirements_the_graph_checks(self):
        rows = schema_table("### Entity fields")
        self.assertEqual({code(row[0]): field_type(row[1]) for row in rows}, graph.FIELD_TYPES)
        self.assertEqual({code(row[0]) for row in rows if row[2] == "yes"}, {"id", "type", "name"})

    def test_the_external_id_kinds_are_the_ones_the_graph_accepts(self):
        rows = schema_table("### External ids")
        self.assertEqual({code(row[0]) for row in rows}, graph.EXTERNAL_ID_KINDS)

    def test_the_standing_fields_have_the_types_the_graph_checks(self):
        rows = schema_table("### Standing")
        self.assertEqual({code(row[0]): field_type(row[1]) for row in rows}, graph.STANDING_FIELDS)
        self.assertEqual({code(row[0]) for row in rows if row[2] == "yes"}, {"checked"})
        self.assertEqual({code(row[0]) for row in rows if row[1].startswith("date")}, graph.DATE_FIELDS)

    def test_the_relation_fields_are_the_ones_every_relation_has(self):
        rows = schema_table("### Relation fields")
        self.assertEqual(tuple(code(row[0]) for row in rows), graph.RELATION_FIELDS)

    def test_each_relation_joins_the_types_the_graph_allows(self):
        rows = schema_table("### Relation types")
        documented = {code(row[0]): (documented_types(row[1]), documented_types(row[2])) for row in rows}
        self.assertEqual(documented, dict(graph.RELATION_ENDS))

    def test_the_relations_extracted_from_a_paper_are_the_ones_islands_counts(self):
        text = read(SCHEMA)
        sentence = text[text.index("The relations other than") :].split(" are the ones extracted", 1)[0]
        self.assertEqual(set(re.findall(r"`([a-z-]+)`", sentence)), graph.RELATION_TYPES - graph.EXTRACTED_RELATIONS)

    def test_the_examples_of_a_source_that_names_a_document_are_the_ones_the_graph_accepts(self):
        text = read(SCHEMA)
        listed = text[text.index("A source **names a document**") :].split("\n\n")[1]
        examples = re.findall(r"such as `([^`]+)`", listed)
        self.assertGreaterEqual(len(examples), 2, listed)
        for example in examples:
            self.assertTrue(graph.names_document(example), example)
        refused = re.search(r"a reason that mentions an id, such as `([^`]+)`", text)
        assert refused, "the schema gives no example of a refused source"
        self.assertFalse(graph.names_document(refused.group(1)))

    def test_the_statuses_their_order_and_which_need_a_document(self):
        rows = schema_table("### Status")
        self.assertEqual([code(row[0]) for row in rows], graph.STRENGTH[::-1], "listed strongest first")
        self.assertEqual({code(row[0]) for row in rows if row[2].startswith("Must name a document")}, graph.CHECKED)
        text = read(SCHEMA)
        order = text[text.index("From weakest to strongest:") :].split(".", 1)[0]
        self.assertEqual(re.findall(r"`([a-z]+)`", order), graph.STRENGTH)


if __name__ == "__main__":
    unittest.main()
