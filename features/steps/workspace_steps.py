"""Steps for the recap and init features."""

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from behave import given, then, when

import recap


def research(context):
    return context.workspace / "research"


@when("the turn ends")
def turn_ends(context):
    context.run_script("recap", ["--stop-hook"], stdin=json.dumps({"cwd": str(context.workspace)}))


@when("the recap page is refreshed")
def page_refreshed(context):
    context.run_script("recap", [])
    data = research(context) / "recap" / "recap-data.js"
    later = max(path.stat().st_mtime for path in research(context).rglob("*") if path.is_file()) + 10
    os.utime(data, (later, later))


@given("a workspace just set up by init")
def workspace_set_up(context):
    context.run_script("init", ["--workspace", "."])
    assert context.result.code == 0, context.result.err


@given('the user added the pin "{text}"')
def added_pin(context, text):
    with open(research(context) / "pins.md", "a", encoding="utf-8") as handle:
        handle.write(f"- **[concept] {text}:** a fact. Added: 2026-11-15\n")


@then("Claude is told to refresh the recap and log the questions")
def told_to_refresh(context):
    assert context.result.code == 0, context.result.err
    answer = json.loads(context.result.out)
    assert answer["decision"] == "block", answer
    assert "recap skill" in answer["reason"] and "user-facts.md" in answer["reason"], answer
    assert "from this session" in answer["reason"], answer


@then("the turn is allowed to end")
def turn_may_end(context):
    assert context.result.code == 0, context.result.err
    assert context.result.out == "", context.result.out


@then("the recap folder holds the page, its script library, and the data")
def recap_folder(context):
    names = sorted(p.name for p in (research(context) / "recap").iterdir())
    assert names == sorted([*recap.PAGE_FILES, "recap-data.js"]), names


@given('the file "{name}" contains the text "{text}"')
def given_file(context, name, text):
    target = context.workspace / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text.replace('\\"', '"').replace("\\n", "\n"), encoding="utf-8")


@when("I run init")
def run_init(context):
    context.run_script("init", ["--workspace", "."])


@then("the workspace has the starter research files")
def starter_files(context):
    for name in ("papers.md", "user-facts.md", "profile.md", "pins.md", "lessons.md", "insights.md"):
        assert (research(context) / name).exists(), name
    assert (research(context) / "graph" / "entities.jsonl").exists()


def rules_text(context):
    return (context.repo / "skills" / "init" / "templates" / "rules.md").read_text(encoding="utf-8").strip()


@then('the file "{name}" is still "{text}"')
def file_unchanged(context, name, text):
    want = text.replace('\\"', '"').replace("\\n", "\n")
    assert (context.workspace / name).read_text(encoding="utf-8") == want, name


def run_hook(context, hook, event):
    stdin = event if isinstance(event, str) else json.dumps(event)
    return context.run_script("init", ["--hook", hook], stdin=stdin)


@when("a session starts in the workspace")
def session_starts(context):
    event = {"cwd": str(context.workspace), "source": "startup"}
    context.session = {hook: run_hook(context, hook, event) for hook in ("rules", "lessons")}


@then("Claude is given the plugin's rules")
def given_rules(context):
    result = context.session["rules"]
    assert result.code == 0 and result.err == "", result.err
    assert result.out.strip() == rules_text(context), result.out[:300]
    assert len(result.out) < 10000, "Claude Code keeps only 10,000 characters of a hook's output"


@then('Claude is given the lessons, including "{text}"')
def given_lessons(context, text):
    result = context.session["lessons"]
    assert result.code == 0 and result.err == "", result.err
    assert text in result.out and "--- research/lessons.md begins ---" in result.out, result.out


def tool_call(context, tool, tool_input):
    event = {"cwd": str(context.workspace), "tool_name": tool, "tool_input": tool_input}
    run_hook(context, "guard", event)


@when('Claude uses {tool} on "{path}"')
def uses_tool(context, tool, path):
    tool_call(context, tool, {"notebook_path" if tool == "NotebookEdit" else "file_path": path})


@then('I am asked to approve it, because of "{text}"')
def asked_to_approve(context, text):
    # Only stdout and the exit code count: Claude Code ignores stderr from a hook that exits 0, and a missing
    # python3 writes to it before the fallback runs.
    assert context.result.code == 0, context.result.err
    output = json.loads(context.result.out)["hookSpecificOutput"]
    assert output["hookEventName"] == "PreToolUse" and output["permissionDecision"] == "ask", output
    assert text in output["permissionDecisionReason"], output


@then("the tool call goes ahead without a prompt from the plugin")
def no_prompt(context):
    assert (context.result.code, context.result.out, context.result.err) == (0, "", ""), context.result


# --- what the recap page shows, made from the data recap.py wrote -------------------------------------------

# Loads the data as the page does, and prints the HTML its own library makes of it for the Activity tab.
RENDER = (
    'const fs = require("fs"), vm = require("vm"); const window = {};'
    ' vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"), { window });'
    " process.stdout.write(require(process.argv[2]).buildRecap(window.RECAP_DATA).html);"
)


def recap_html(context):
    node = shutil.which("node")
    assert node, "these steps run the page's library, which needs Node"
    page = research(context) / "recap"
    done = subprocess.run(
        [node, "-e", RENDER, str(page / "recap-data.js"), str(page / "recap-lib.js")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def papers_under(html, heading):
    found = re.search(rf"<h3>{re.escape(heading)} \(\d+\)</h3><ul>(.*?)</ul>", html)
    return found.group(1) if found else ""


@given('the reading list holds "{title}" as {paper_id} with the status {status}')
def reading_list_row(context, title, paper_id, status):
    row = f"| 2026-11-23 | {title} | {paper_id} | {status} | - | test | A summary. |\n"
    with open(research(context) / "papers.md", "a", encoding="utf-8") as handle:
        handle.write(row)


@then("the Activity tab counts {count:d} {label}")
def activity_counts(context, count, label):
    html = recap_html(context)
    assert f"<b>{count}</b><span>{label}</span>" in html, html[:600]


@then('the Activity tab lists "{title}" under "{heading}"')
def activity_lists(context, title, heading):
    listed = papers_under(recap_html(context), heading)
    assert f">{title}</a>" in listed, f"{title!r} not under {heading!r}: {listed!r}"


@then('the Activity tab does not list "{title}" under "{heading}"')
def activity_does_not_list(context, title, heading):
    listed = papers_under(recap_html(context), heading)
    assert f">{title}</a>" not in listed, f"{title!r} is under {heading!r}: {listed!r}"


# --- the plugin itself ---------------------------------------------------------------------------------------


# --- the documentation ----------------------------------------------------------------------------------


@then("Claude is told the workspace's full path")
def told_the_path(context):
    path = str(context.workspace.resolve())
    told = context.session["lessons"].out
    assert f"This session's workspace is '{path}'." in told, told


@when("arXiv is asked to save a paper from a folder outside the workspace")
def fetch_outside(context):
    folder = tempfile.TemporaryDirectory()
    context.add_cleanup(folder.cleanup)
    context.elsewhere = Path(folder.name).resolve()
    context.run_script("arxiv", ["fetch", "2401.00001"], cwd=context.elsewhere)


@then("the error names that folder")
def names_the_folder(context):
    assert f"no research workspace in '{context.elsewhere}'" in context.result.err, context.result.err


@when("I run debug {command}")
def run_debug(context, command):
    context.run_script("debug", command.split())


@when("init runs in a folder inside the workspace without naming one")
def init_inside(context):
    context.elsewhere = context.workspace / "notes"
    context.elsewhere.mkdir()
    context.run_script("init", [], cwd=context.elsewhere)


@then("no research folder was made there")
def nothing_made(context):
    assert not (context.elsewhere / "research").exists()


@when("arXiv is asked to save a paper from a project with its own research folder inside the workspace")
def fetch_from_project(context):
    project = context.workspace / "code"
    (project / "research").mkdir(parents=True)
    # A saved copy is reused, so the command answers without asking arXiv.
    saved = research(context) / "fulltext" / "2401.00001.md"
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_text("# A saved paper\n", encoding="utf-8")
    context.run_script("arxiv", ["fetch", "2401.00001"], cwd=project)


@then("the paper's folder is looked for in my workspace")
def found_in_workspace(context):
    assert context.result.code == 0, context.result.err
    expected = context.workspace.resolve() / "research" / "fulltext" / "2401.00001.md"
    assert Path(json.loads(context.result.out)["path"]) == expected, context.result.out


def outside(context):
    folder = tempfile.TemporaryDirectory()
    context.add_cleanup(folder.cleanup)
    context.elsewhere = Path(folder.name).resolve()
    return context.elsewhere


@when('arXiv is asked to search and save the result as "{name}" from a folder outside the workspace')
def arxiv_search_out(context, name):
    context.target = outside(context) / name
    context.run_script("arxiv", ["search", "memory", "--out", str(context.target)], cwd=context.elsewhere)


@when('Semantic Scholar is asked to search and save the result as "{name}" from a folder outside the workspace')
def s2_search_out(context, name):
    context.target = outside(context) / name
    context.run_script("scholar", ["search", "memory", "--out", str(context.target)], cwd=context.elsewhere)


@then("the error says the file must be in a temporary folder")
def must_be_temporary(context):
    assert "--out must name a file" in context.result.err, context.result.err
    assert "temporary folder" in context.result.err, context.result.err


@then("no file was saved there")
def no_file_saved(context):
    assert not context.target.exists(), context.target


@given("my cache folder is a file")
def cache_is_a_file(context):
    home = tempfile.TemporaryDirectory()
    context.add_cleanup(home.cleanup)
    (Path(home.name) / ".cache").mkdir()
    (Path(home.name) / ".cache" / "paper-research").write_text("a file", encoding="utf-8")
    context.home = home.name


@given('arXiv refused requests to "{host}" a few minutes ago')
def arxiv_refused(context, host):
    # The record is kept once for the machine, in the user's own cache, so the scenario gets a home of its own.
    home = tempfile.TemporaryDirectory()
    context.add_cleanup(home.cleanup)
    context.home = home.name
    cache = Path(home.name) / ".cache" / "paper-research"
    cache.mkdir(parents=True)
    (cache / f"arxiv-refused-{host}").write_text(f"{time.time() + 600!r} 1", encoding="utf-8")


@when("I run arxiv {command}")
def run_arxiv(context, command):
    # With a refusal on record the command stops before any request, so these scenarios never reach arXiv.
    context.run_script("arxiv", shlex.split(command), env={"HOME": context.home, "USERPROFILE": context.home})


@when("from a folder outside the workspace I run arxiv {command}")
def run_arxiv_outside(context, command):
    env = {"HOME": context.home, "USERPROFILE": context.home}
    context.run_script("arxiv", shlex.split(command), cwd=outside(context), env=env)


@then("no paper was saved")
def nothing_saved(context):
    saved = [path for folder in ("fulltext", "pdfs") for path in (research(context) / folder).glob("*")]
    assert not saved, saved


@when("arXiv is asked for a paper from a folder outside the workspace")
def arxiv_paper_outside(context):
    # The cache is used before any request, so the command stops without asking arXiv.
    env = {"HOME": context.home, "USERPROFILE": context.home}
    context.run_script("arxiv", ["paper", "2401.00001"], cwd=outside(context), env=env)


@then("the error says it can't use the cache folder")
def cache_refused(context):
    assert "can't use" in context.result.err and "to space requests" in context.result.err, context.result.err


@then("the error has no traceback")
def no_traceback(context):
    assert "Traceback" not in context.result.err, context.result.err


@given('a pairs file "{name}" with a "{kind}" pair of "{label}" from "{first}" to "{second}"')
def write_pairs(context, name, kind, label, first, second, change=None):
    row = {
        "kind": kind,
        "label": label,
        "type": "tool",
        "source": "wikidata",
        "split": "dev",
        "existing": {"gold": "a", "name": first, "aliases": [], "ids": {}},
        "new": {"gold": "b", "name": second, "ids": {}},
        **({"messy": change} if change else {}),
    }
    (context.workspace / name).write_text(json.dumps(row) + "\n", encoding="utf-8")


@when('I run the evaluation on "{name}" with --strict')
def run_evaluation_strict(context, name):
    context.run_script("evaluate", ["--pairs", name, "--strict"])


@when('I run the evaluation on "{name}"')
def run_evaluation(context, name):
    context.run_script("evaluate", ["--pairs", name])


@given('a pairs file "{name}" with a messy pair from "{first}" to "{second}" by "{change}"')
def write_messy_pairs(context, name, first, second, change):
    write_pairs(context, name, "messy", "same", first, second, change)


@when("I run the evaluation on the committed pairs")
def run_evaluation_committed(context):
    context.run_script("evaluate", ["--split", "dev"])


@when('I run the evaluation with the pairs files "{first}" and "{second}"')
def run_evaluation_two(context, first, second):
    context.run_script("evaluate", ["--pairs", first, second])


@given("the fact log holds a fact from {day}")
def fact_from(context, day):
    with open(research(context) / "user-facts.md", "a", encoding="utf-8") as handle:
        handle.write(f"{day} | preference | stated | Prefers short answers\n")


@given('the reading list holds "{title}" added on {day}')
def reading_list_row_on(context, title, day):
    row = f"| {day} | {title} | ARXIV:2611.00099 | read | - | test | A summary. |\n"
    with open(research(context) / "papers.md", "a", encoding="utf-8") as handle:
        handle.write(row)


@then("Claude is told the newest fact is from {day}, {days:d} days before the newest paper")
def told_the_gap(context, day, days):
    reason = json.loads(context.result.out)["reason"]
    assert f"The newest fact in user-facts.md is from {day}, {days} days before the newest paper" in reason, reason


@then("Claude is not told about a gap in the facts")
def not_told_the_gap(context):
    answer = json.loads(context.result.out)
    assert answer["decision"] == "block" and "days before the newest paper" not in answer["reason"], answer


@then("the Activity tab says the last fact is from {day}, {days:d} days earlier")
def page_names_the_gap(context, day, days):
    html = recap_html(context)
    assert f"the last fact in user-facts.md is from {day}, {days} days earlier" in html, html[:800]


@then("the Activity tab says nothing about the last fact")
def page_silent(context):
    html = recap_html(context)
    assert "last fact in user-facts.md" not in html, html[:800]
