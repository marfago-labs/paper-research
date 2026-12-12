#!/usr/bin/env python3
"""Query and change the workspace knowledge graph. Standard library only.

Read: validate, stats, search, neighbours, path, dupes, islands.
standing-due writes the ids of the papers whose citation counts need checking again to a file.
Write: add, update, link, unlink, merge, remove, cites, standing. Every write checks for duplicates and
validates the whole graph before saving, so never edit the JSONL files by hand.
Run from the workspace root. The graph is drawn by the recap skill's page.
Exit codes: 0 success, 1 error or nothing found, 2 usage error,
3 possible duplicates found (add refused until you decide).
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import itertools
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
from collections import Counter, defaultdict, deque
from fractions import Fraction
from pathlib import Path

# The debug skill's helper records events while debugging is on.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "debug" / "scripts"))  # pragma: no mutate
import debuglog  # noqa: E402  (after the path is set)

DEFAULT_DATA_DIR = Path("research") / "graph"

ENTITY_TYPES = {
    "paper",
    "author",
    "concept",
    "method",
    "model",
    "dataset",
    "tool",
    "organisation",
    "insight",
}
PEOPLE = {"author", "organisation"}
# A paper may wait in the reading list with no links until it is read. Every other entity comes from one.
MAY_STAND_ALONE = {"paper"}
PROPOSED = "--link-from <paper> proposes"
# The first link to suggest when an entity is added with none: one that its type can have with a paper.
FIRST_LINK_EXAMPLE = {
    "author": "--link-from <paper> authored-by",
    "organisation": "--link-from <paper> authored-by",
    "insight": "--link-to derived-from <paper>",
}
WORKS = {kind for kind in ENTITY_TYPES if kind not in PEOPLE}
# The entity types each relation may join, as (from, to). Only the relations whose meaning is clear are narrowed:
# the ones between works join any two works, such as a model derived from another model, and related-to joins anything.
# A work that people make, such as a paper or a model, can be authored-by an author or an organisation.
RELATION_ENDS = {
    "authored-by": ({"paper", "method", "model", "dataset", "tool"}, PEOPLE),
    "cites": ({"paper"}, {"paper"}),
    "evaluates-on": ({"paper", "method", "model", "tool"}, {"dataset"}),
    "proposes": ({"paper", *PEOPLE}, {"concept", "method", "model", "dataset", "tool"}),
    "uses": (WORKS, WORKS),
    "builds-on": (WORKS, WORKS),
    "contradicts": (WORKS, WORKS),
    "derived-from": (WORKS, WORKS),
    "compared-with": (WORKS, WORKS),
    "related-to": (ENTITY_TYPES, ENTITY_TYPES),
}
RELATION_TYPES = set(RELATION_ENDS)
# verified: checked in the source itself. reported: checked in a source that quotes another study, such as a survey,
# so the claim is only as good as that study. inferred: Claude's own reading.
STRENGTH = ["inferred", "reported", "verified"]  # weakest first: when two links merge into one, the stronger stays
STATUSES = set(STRENGTH)
CHECKED = {"verified", "reported"}  # checked against a document, so the source must name it
EXTERNAL_ID_KINDS = {"s2", "arxiv", "doi", "hf", "github", "orcid"}
# Relations that come from reading a paper, as opposed to authors, citations, or insights.
EXTRACTED_RELATIONS = {"uses", "evaluates-on", "builds-on", "proposes", "related-to", "contradicts", "compared-with"}
# The source recorded on cites relations, by the list of the Semantic Scholar record they come from.
CITATION_SOURCES = {"references": "Semantic Scholar references", "citations": "Semantic Scholar citations"}
OUTGOING = {"references"}  # a paper cites its references; its citations cite it
FILES = ("entities.jsonl", "relations.jsonl")
LOCK_FILE, COMMIT_FILE = ".lock", ".commit"
LOCK_WAIT = 15  # seconds; pragma: no mutate (a tuning value: tests use the name)
# The free-text details an entity may have. no_authors says why a paper has no author to record, such as an
# anonymous submission, so validate doesn't ask for its authors.
DETAILS = ("url", "note", "no_authors")
REASON_SHOWN = 200  # pragma: no mutate (a display length: tests use the name)
LIST_SHOWN = 50  # pragma: no mutate (lines of list before the cut: tests use the name)
FIELD_TYPES = {
    "id": str,
    "type": str,
    "name": str,
    "aliases": list,
    "url": str,
    "note": str,
    "no_authors": str,
    "ids": dict,
    "distinct_from": list,
    "standing": dict,
}
# A paper's standing in the research community, copied from Semantic Scholar with the date it was checked,
# because citation counts change. Only checked is required: a record may lack the venue or year.
STANDING_FIELDS = {"citations": int, "influential": int, "venue": str, "year": int, "checked": str}
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
DATE_FIELDS = {"checked"}  # standing fields that hold a date
RELATION_FIELDS = ("from", "rel", "to", "source", "status")
TYPE_NAMES = {str: "text", list: "a list of text", dict: "an object"}
# dupes compares only entities that share a key. A character trigram shared by more than this many entities of
# one type is too common to say anything, so it is skipped. Names and external ids are always compared.
BLOCK_CAP = 50  # pragma: no mutate (a tuning value: tests use the name)
UNCAPPED_KEYS = {"ext", "name"}  # block key kinds always compared, however many share them
# How much of the shorter name's character trigrams the other name must share to be a possible duplicate. This is
# the one setting of the detector: raise it if add holds too often, lower it if duplicates get through. It can't
# remove holds where one name contains the other ('MoE' and 'MoE-LLaVA'), which always score 1.0. If those become
# a problem, weight each trigram by how rare it is in the graph (IDF) rather than adding rules: still one score.
SIMILARITY = 0.5
ID_ALIAS = re.compile(r"(ARXIV|DOI):(.+)", re.I)
ARXIV_VERSION = re.compile(r"v\d+$")  # 2401.12345v2 and 2401.12345 are one work
# Verified and reported mean checked against a source, so the source must start with a document someone can look up:
# an arXiv or DOI id, a link, a place in a paper of the graph (paper:<id>, <section>), or Semantic Scholar's data. Only
# the start counts, because a reason that merely mentions an id ("same group as paper:x") is an inference, not a source.
DOCUMENT = re.compile(r"^\s*(?:(?:ARXIV|DOI):\S|paper:[^\s,]+,\s*\S|https?://\S|Semantic Scholar\b)", re.I)
SOURCE_FIX = (
    "mark it --status inferred, or give a source that names the document, such as 'ARXIV:2401.00001, §3.2',"
    " a DOI, a link, or 'Semantic Scholar'"
)


class GraphError(Exception):
    pass


def read_jsonl(path):
    records = []
    if not path.exists():
        raise GraphError(f"missing file: '{path}'")
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError as err:
            raise GraphError(f"{path.name}:{number}: invalid JSON: {err}") from None
        if not isinstance(record, dict):
            raise GraphError(f"{path.name}:{number}: expected a JSON object")
        records.append(record)
    return records


def load(directory):
    return read_jsonl(directory / "entities.jsonl"), read_jsonl(directory / "relations.jsonl")


def is_paper(entity):
    return entity.get("type") == "paper"


def is_separator(char):
    """Whitespace, which takes in all of Unicode category Z, dashes (Pd), and connectors such as '_' (Pc)."""
    return char.isspace() or unicodedata.category(char) in ("Pd", "Pc")


def name_key(text):
    """The key that must be unique within a type, and the only match on name strong enough to refuse.

    Canonically composed (NFC), so a decomposed 'Jürgen' copied from a PDF is the same name; case folded; without
    separators. Nothing else is removed, so 'GPT-4' is 'gpt 4', but 'C++' is not 'C' and 'Jürgen' is not 'Jurgen':
    those are left to the similarity score, which only ever holds for a decision.
    """
    text = unicodedata.normalize("NFC", str(text)).casefold()
    return "".join(char for char in text if not is_separator(char))


def ascii_spelling(char):
    """ASCII as itself, other letters from their Unicode name without its marks ('đ', D WITH STROKE, as 'd'; 'μ'
    as 'mu'), and any other letter or digit by its code point ('张' as 'u5f20')."""
    if char.isascii():
        return char
    words = unicodedata.name(char, "").split(" WITH ")[0].split()
    if char.isalpha() and words and words[-1].isalpha():  # character names are always ASCII
        return words[-1].lower()
    return f" u{ord(char):x} "


def loose(text):
    """The form names are compared in for similarity, and ids are made from: case folded, decomposed, without
    marks, letters and digits only and spelled in ASCII, with words separated by single spaces. It is generous on
    purpose, since a similar name is only ever held for a decision."""
    chars = (
        ascii_spelling(char) if unicodedata.category(char)[0] in "LN" else " "
        for char in unicodedata.normalize("NFKD", str(text).casefold())
        if not unicodedata.category(char).startswith("M")
    )
    return " ".join("".join(chars).split())


def trigrams(text):
    padded = f" {loose(text)} "
    return {padded[i : i + 3] for i in range(len(padded) - 2)}


def similarity(x, y):
    """The share of the shorter name's character trigrams that the other name has too, from 0 to 1."""
    grams_x, grams_y = trigrams(x), trigrams(y)
    return len(grams_x & grams_y) / min(len(grams_x), len(grams_y)) if grams_x and grams_y else 0.0


def slugify(text):
    """A readable id from a name. An id only has to be unique, and add finds a free one, so it decides nothing.
    A name with no letters or digits, such as '+', gets the code points of its characters: 'u2b'."""
    slug = re.sub(r"[^a-z0-9]+", "-", loose(text)).strip("-")
    slug = slug or "-".join(f"u{ord(char):x}" for char in str(text) if not char.isspace())
    if not slug:
        raise GraphError(f"can't make an id from {text!r}; give one with --slug")
    return slug


def free_id(entities, entity_id):
    """entity_id, or entity_id-2, -3, and so on, whichever no entity has yet."""
    taken = {entity["id"] for entity in entities}
    candidate, number = entity_id, 2
    while candidate in taken:
        candidate, number = f"{entity_id}-{number}", number + 1
    return candidate


def labels(entity):
    """The entity's name and aliases, leaving out aliases that are identifiers."""
    return [entity["name"], *(a for a in entity.get("aliases", []) if not ID_ALIAS.fullmatch(a.strip()))]


# How an id is written in another way: a prefix or a web address that is not part of the id.
ID_WRAPPERS = {
    "s2": re.compile(r"^s2:"),
    "arxiv": re.compile(r"^(?:arxiv:|(?:https?://)?(?:www\.)?arxiv\.org/(?:abs|pdf|html)/)"),
    "doi": re.compile(r"^(?:doi:|(?:https?://)?(?:dx\.)?doi\.org/)"),
    "github": re.compile(r"^(?:github:|(?:https?://)?(?:www\.)?github\.com/|git@github\.com:)"),
    "hf": re.compile(r"^(?:hf:|(?:https?://)?(?:www\.)?huggingface\.co/)?(?:datasets/|spaces/)?"),
    "orcid": re.compile(r"^(?:orcid:|(?:https?://)?(?:www\.)?orcid\.org/)"),
}


README_PAGE = re.compile(r"(?:^|/)readme(?:\.[^/]*)?$")  # the page GitHub shows for a folder


def repo_key(path):
    """'owner/name' of a repository, written with or without a link to one of its pages. A link into a folder of it,
    '.../tree/<ref>/<folder>', keeps the folder ('owner/name/<folder>', the ref dropped), and so does a link to a
    file, '.../blob/<ref>/<folder>/<file>', but for a README, the page GitHub shows for the folder: papers cite one
    repository for many things, such as the models of a monorepo, and two files of a folder are two things. Known
    limit: a ref with a slash ('release/v1') is read as a folder, the same on both sides of a pair."""
    parts = path.split("/")
    rest = [part for part in parts[4:] if part]
    page = README_PAGE.sub("", "/".join(rest)).split("/")
    inside = {"tree": rest, "blob": [part for part in page if part]}.get("".join(parts[2:3]), [])
    return "/".join([*parts[:2], *inside]).removesuffix(".git")


def id_key(value, kind=""):
    """How external id values compare: without surrounding spaces, case, a prefix such as 'S2:' or a
    web address ('Org/Repo/' written as a GitHub link is 'org/repo', and so is a link to one of its pages, but not a
    link to a folder of it), and an arXiv id without its version, as
    2401.12345v2 and 2401.12345 are one work. Every comparison of ids uses it, so a different way of writing an id
    is never a conflict."""
    kind = kind.lower()
    key = str(value).strip().casefold()
    wrapper = ID_WRAPPERS.get(kind)
    if wrapper:
        key = wrapper.sub("", key)
    if kind in ("github", "hf", "arxiv"):
        key = re.split(r"[?#]", key)[0]  # a link's query or fragment ('?tab=readme', '#readme') is not part of the id
    if kind in ("github", "hf"):
        key = repo_key(key)
    return ARXIV_VERSION.sub("", key.removesuffix(".pdf")) if kind == "arxiv" else key


def external_keys(entity):
    """Stable identifiers as (kind, value) pairs, from ids, ID aliases, and arXiv paper ids."""
    keys: set[tuple[str, ...]] = set()
    ids = entity.get("ids")
    if isinstance(ids, dict):
        keys.update((kind, id_key(value, kind)) for kind, value in ids.items())
    for alias in entity.get("aliases", []):
        match = ID_ALIAS.fullmatch(alias.strip())
        if match:
            kind = match.group(1).lower()
            keys.add((kind, id_key(match.group(2), kind)))
    slug = str(entity.get("id", "")).partition(":")[2]
    if is_paper(entity) and re.fullmatch(r"\d{4}\.\d{4,5}", slug):
        keys.add(("arxiv", slug))
    return keys


def match_reasons(a, b):
    """Why two entities of the same type might be the same thing. Empty if no reason.

    A shared external id or the same name is strong. A name equal to the other's alias, or a similar name, is weak:
    an alias such as an acronym can stand for more than one thing. Similarity compares the two names only, not
    aliases: a short alias such as 'RAG' would score high against any name that starts the same way ('RAGAS').
    """
    reasons = [f"same id ({kind})" for kind, _ in sorted(external_keys(a) & external_keys(b))]
    if name_key(a["name"]) and name_key(a["name"]) == name_key(b["name"]):
        return reasons + ["same name"]
    if {name_key(x) for x in labels(a)} & {name_key(y) for y in labels(b)} - {""}:
        return reasons + ["same name as an alias"]
    score = similarity(a["name"], b["name"])
    return reasons + [f"similar name ({score:.2f})"] if score >= SIMILARITY else reasons


def marked_distinct(a, b):
    return b["id"] in a.get("distinct_from", []) or a["id"] in b.get("distinct_from", [])


def conflicting_ids(a, b):
    """Kinds of external id that both entities have, with different values: evidence they are different things."""
    ids_a, ids_b = a.get("ids"), b.get("ids")
    if not (isinstance(ids_a, dict) and isinstance(ids_b, dict)):
        return []
    return sorted(
        kind for kind in ids_a.keys() & ids_b.keys() if id_key(ids_a[kind], kind) != id_key(ids_b[kind], kind)
    )


def arxiv_ids(entity):
    """The entity's arXiv ids, from any source, without a version: 2401.12345v2 is 2401.12345."""
    return {value for kind, value in external_keys(entity) if kind == "arxiv"}


def different_papers(a, b):
    """Whether two papers have arXiv ids and share none. An arXiv id names one work across its versions, so they are
    two works. A different DOI is no such evidence: a preprint and its published version often have one each."""
    ids_a, ids_b = arxiv_ids(a), arxiv_ids(b)
    return is_paper(a) and is_paper(b) and bool(ids_a) and bool(ids_b) and not ids_a & ids_b


# A size ("125M", "1.5B", "8 B", "8x7B"), a version ("v2", "v1.5") or a bare number ("3", "3.5", the 3 of "Qwen3") in
# a name, with a letter or a digit on neither side. A number before "shot" is a setting, not a version.
SIZE_OR_VERSION = re.compile(
    r"(?<![A-Za-z0-9.])(?P<times>\d+)x(?P<each>\d+(?:\.\d+)?)\s?(?P<unit0>[kmbt])(?![A-Za-z0-9])"
    r"|(?<![A-Za-z0-9.])(?P<size>\d+(?:\.\d+)?)\s?(?P<unit>[kmbt])(?![A-Za-z0-9])(?![\s-]?shot)"
    r"|(?<![A-Za-z0-9.])v(?P<v>\d+(?:\.\d+)*)(?![A-Za-z0-9])(?!\.\d)"
    r"|(?<![0-9.])(?P<bare>\d+(?:\.\d+)*)(?![A-Za-z0-9])(?!\.\d)(?![\s-]?shot)",
    re.IGNORECASE,
)
SIZE_UNITS = {"k": 10**3, "m": 10**6, "b": 10**9, "t": 10**12}
# The entity types whose versions and sizes are each a thing of their own: "each version is its own entity".
VERSIONED = {"model", "dataset", "tool", "method"}
# The kinds of id that settle a pair: two entities with different ids of one of them are two things. A DOI does
# not, since one thing can have several (a Zenodo concept DOI and the DOI of one of its versions, a preprint and its
# published version).
SETTLING_IDS = {"arxiv", "s2", "orcid", "ror", "github", "hf"}
# The types whose one thing can sit under two ids of one kind: Semantic Scholar splits a person across profiles. Their
# conflicting ids tell nothing until the rate of split profiles in real graphs is known.
SPLIT_IDS = {"author"}


# A year written in full: its last two digits are how it is written short (2014 and '14, 2003 and 03).
YEAR = re.compile(r"^(?:19|20)(\d\d)$")


def version_of(text):
    """A version as numbers, so that 3 and 3.0 are one version and 3.10 is not 3.1."""
    numbers = [int(part) for part in text.split(".")]
    last = max((i for i, number in enumerate(numbers) if number), default=0)
    return tuple(numbers[: last + 1])


def token_value(found):
    """What a size or version token means, apart from how it is written: 8B and 8.0B are one size, 1.5B and 1500M
    are one size, v2 and 2 are one version, 2014 and 14 (or 2003 and 03) are one year."""
    if found["times"]:
        return "size", int(found["times"]) * Fraction(found["each"]) * SIZE_UNITS[found["unit0"].lower()]
    if found["size"]:
        return "size", Fraction(found["size"]) * SIZE_UNITS[found["unit"].lower()]
    return "version", version_of(YEAR.sub(r"\1", found["v"] or found["bare"]))


def size_version_splits(name):
    """[(value, rest)] for each size or version token in the name: what the token means, and the name without it."""
    text = str(name)
    return [
        (token_value(found), loose(text[: found.start()] + " " + text[found.end() :]))
        for found in SIZE_OR_VERSION.finditer(text)
    ]


def sibling_versions(a, b):
    """Whether two names differ only in a size or version: 'Llama-3.2-1B' and 'Llama-3.2-8B', 'GPT-4' and 'GPT-5'.

    Dropping one such token from each leaves the same words, and the two tokens mean different things. A letter or a
    suffix is a different difference ('GPT-4' and 'GPT-4o', 'Llama-3.2-1B' and 'Llama-3.2-1B-Instruct'), so those
    are still held for a decision, as are names whose tokens mean the same ('8B' and '8 B', '1.5B' and '1500M',
    'Claude 3' and 'Claude 3.0'): one thing written twice. A known miss: a version written without its dot ('GPT-3.5'
    and 'GPT-35', 'Qwen2.5' and 'Qwen25') reads as two versions, since '35' could as well be a version of its own.
    """
    splits_b = size_version_splits(b)
    return any(
        rest_a and rest_a == rest_b and value_a != value_b
        for value_a, rest_a in size_version_splits(a)
        for value_b, rest_b in splits_b
    )


def apart(entity, new):
    """The ways the data tells two entities of one type apart, so that a similar name alone is no reason to hold
    them: {'ids'} when an id that settles a pair conflicts, {'versions'} when their names differ only in a size or
    version and the type has versions of its own. For papers only different arXiv ids conflict (a preprint and its
    published version have one DOI each), and for authors nothing does, as Semantic Scholar splits one person across
    profiles."""
    found = set()
    if is_paper(entity) and is_paper(new):
        if different_papers(entity, new):
            found.add("ids")
    elif entity["type"] not in SPLIT_IDS and SETTLING_IDS.intersection(conflicting_ids(entity, new)):
        found.add("ids")
    if entity["type"] in VERSIONED and sibling_versions(entity["name"], new["name"]):
        found.add("versions")
    return found


def judged(entity, new):
    """(reasons, strong) for a possible duplicate.

    A shared external id is the strongest evidence there is, so it is always strong. A conflicting id only weakens
    a match on the name, so two people named 'Wei Zhang' with different Semantic Scholar ids are held for a
    decision, not refused. A similar name alone is no reason to hold two entities that `apart()` tells apart, such as
    two papers with different arXiv ids or two models whose names differ only in a size. The same name or alias still
    is, as the graph allows a shared name only when marked distinct.
    """
    reasons = match_reasons(new, entity)
    if reasons and all(r.startswith("similar name") for r in reasons) and apart(entity, new):
        return [], False
    conflicts = conflicting_ids(entity, new)
    strong = any(r.startswith("same id") for r in reasons) or ("same name" in reasons and not conflicts)
    if reasons and conflicts:
        reasons = reasons + [f"but a different {kind} id" for kind in conflicts]
    return reasons, strong


def candidates(entities, new):
    """Existing entities that might be the same as new: (entity, reasons, strong)."""
    found = []
    for entity in entities:
        if entity["type"] != new["type"] or marked_distinct(entity, new):
            continue
        reasons, strong = judged(entity, new)
        if reasons:
            found.append((entity, reasons, strong))
    return found


def block_keys(entity):
    """Cheap keys that likely duplicates share, so dupes doesn't compare every pair."""
    keys = {("ext",) + key for key in external_keys(entity)}
    keys.update(("name", name_key(label)) for label in labels(entity))
    keys.update(("gram", gram) for gram in trigrams(entity["name"]))  # similarity compares names, not aliases
    return keys


def block_index(entities):
    """Positions of the entities that share each (type, block key)."""
    index = defaultdict(list)
    for position, entity in enumerate(entities):
        for key in block_keys(entity):
            index[(entity["type"], key)].append(position)
    return index


def candidate_pairs(entities):
    """Pairs of positions worth comparing: those sharing a name, an id, or a trigram that few entities share."""
    pairs: set[tuple[int, int]] = set()
    for (_, key), positions in block_index(entities).items():
        if len(positions) <= BLOCK_CAP or key[0] in UNCAPPED_KEYS:
            pairs.update(itertools.combinations(positions, 2))  # positions ascend, so i < j
    return pairs


def dupes(entities):
    """Pairs of entities that might be duplicates: (a, b, reasons)."""
    found = []
    for i, j in sorted(candidate_pairs(entities)):
        a, b = entities[i], entities[j]
        reasons = [] if marked_distinct(a, b) else judged(a, b)[0]
        if reasons:
            found.append((a, b, reasons))
    return found


def islands(entities, relations):
    """Papers with nothing extracted from them yet: only author, citation, or insight links.

    A paper is extracted by the links that start from it, the ones made when it is read. A link that points at it
    doesn't count: when paper A builds on paper B, B may never have been opened."""
    extracted = {relation["from"] for relation in relations if relation["rel"] in EXTRACTED_RELATIONS}
    return [entity for entity in entities if is_paper(entity) and entity["id"] not in extracted]


def type_errors(entity):
    """Problems with the types of an entity's fields, checked before anything else uses them."""
    errors = []
    for field, kind in FIELD_TYPES.items():
        value = entity.get(field)
        if field in entity and (
            # pragma: no mutate below: types are unique objects, so `==` agrees with `is`.
            not isinstance(value, kind)
            or (kind is list and not all(isinstance(item, str) for item in value))  # pragma: no mutate
        ):
            errors.append(f"{entity['id']}: {field} must be {TYPE_NAMES[kind]}")
    return errors


def shape_errors(entity):
    """Problems that stop an entity from being checked further: no id or name, or fields of the wrong type."""
    entity_id, name = entity.get("id"), entity.get("name")
    if not (isinstance(entity_id, str) and entity_id and isinstance(name, str) and name):
        return [f"entity needs an id and a name: {entity}"]
    return type_errors(entity)


def field_errors(entity):
    """Problems with an entity's type, id prefix, and url."""
    entity_id, entity_type, url = entity["id"], entity.get("type"), entity.get("url")
    errors = []
    if entity_type not in ENTITY_TYPES:
        errors.append(f"{entity_id}: unknown type {entity_type!r}")
    if not entity_id.startswith(f"{entity_type}:"):
        errors.append(f"{entity_id}: id must start with '{entity_type}:'")
    if url and not re.match(r"https?://", url):
        errors.append(f"{entity_id}: url must start with http:// or https://")
    return errors + standing_errors(entity)


def valid_standing_field(field, value):
    """Whether one field of a standing is known and of the right type: a count is a whole number, not negative,
    and checked is a date."""
    kind = STANDING_FIELDS.get(field)
    # pragma: no mutate on this line and the `is int` below: types and None are unique objects, so `==` agrees.
    right_type = kind is not None and type(value) is kind  # pragma: no mutate
    if not right_type:
        return False
    if kind is int:  # pragma: no mutate
        return value >= 0
    return field not in DATE_FIELDS or bool(DATE.fullmatch(value))


def standing_errors(entity):
    """Problems with a paper's standing: only papers have one, and it names the fields that are wrong."""
    if "standing" not in entity:
        return []
    standing, entity_id = entity["standing"], entity["id"]
    if not is_paper(entity):
        return [f"{entity_id}: only papers have a standing"]
    bad = [field for field, value in standing.items() if not valid_standing_field(field, value)]
    if "checked" not in standing:
        bad.append("checked")
    if not bad:
        return []
    return [
        f"{entity_id}: standing has bad or missing {', '.join(sorted(bad))}"
        " (counts are whole numbers, venue is text, checked is a date like 2026-01-31)"
    ]


def name_errors(entity, names):
    """Names and aliases already used by another entity of the same type. Records this entity's names."""
    errors = []
    for label in [entity["name"], *entity.get("aliases", [])]:
        other = names.setdefault((entity.get("type"), name_key(label)), entity)
        if other["id"] != entity["id"] and not marked_distinct(entity, other):
            errors.append(f"{entity['id']}: {label!r} is already used by {other['id']}")
    return errors


def valid_ids(ids):
    return isinstance(ids, dict) and all(
        kind in EXTERNAL_ID_KINDS and isinstance(value, str) and value.strip() for kind, value in ids.items()
    )


def external_errors(entity, external):
    """Bad external ids, or ones already used by another entity of the same type. Records this entity's ids."""
    if not valid_ids(entity.get("ids", {})):
        return [f"{entity['id']}: ids must map {sorted(EXTERNAL_ID_KINDS)} to non-empty text"]
    errors = []
    for kind, value in external_keys(entity):
        key = (entity.get("type"), kind, value)
        if external.setdefault(key, entity["id"]) != entity["id"]:
            errors.append(f"{entity['id']}: {kind} id {value!r} is already used by {external[key]}")
    return errors


def distinct_errors(entities, ids):
    return [
        f"{entity['id']}: distinct_from has an unknown entity {other!r}"
        for entity in entities
        for other in entity.get("distinct_from", [])
        if other not in ids or other == entity["id"]
    ]


def entity_errors(entities):
    """Every problem with the entities, and the set of their ids."""
    errors, ids, checked = [], set(), []
    names: dict[tuple[str, str], dict] = {}  # names are unique within a type, not across types
    external: dict[tuple[str, ...], str] = {}  # like names, external ids are unique within a type
    for entity in entities:
        problems = shape_errors(entity)
        if problems:
            errors.extend(problems)
            continue
        checked.append(entity)
        if entity["id"] in ids:
            errors.append(f"duplicate entity id: {entity['id']}")
        ids.add(entity["id"])
        errors += field_errors(entity) + name_errors(entity, names) + external_errors(entity, external)
    return errors + distinct_errors(checked, ids), ids


def relation_problems(relation, ids, seen):
    """Every problem with one relation. Records it in seen, to catch the same relation twice."""
    bad = [field for field in RELATION_FIELDS if not isinstance(relation.get(field, ""), str)]
    if bad:
        return [f"relation fields must be text: {', '.join(bad)} in {relation}"]
    start, rel, end = relation.get("from"), relation.get("rel"), relation.get("to")
    label = f"{start} {rel} {end}"
    checks = [
        (start not in ids, f"{label}: unknown entity {start!r}"),
        (end not in ids, f"{label}: unknown entity {end!r}"),
        (start == end, f"{label}: an entity can't connect to itself"),
        (rel not in RELATION_TYPES, f"{label}: unknown relation {rel!r}"),
        (not relation.get("source"), f"{label}: needs a source"),
        (relation.get("status") not in STATUSES, f"{label}: status must be {', '.join(sorted(STATUSES))}"),
        ((start, rel, end) in seen, f"{label}: duplicate relation"),
    ]
    seen.add((start, rel, end))
    return [message for failed, message in checks if failed]


def validate(entities, relations):
    errors, ids = entity_errors(entities)
    seen: set[tuple] = set()
    for relation in relations:
        errors += relation_problems(relation, ids, seen)
    return errors


def search(entities, text):
    """Entities whose id, name, note, or alias contains text, compared loosely."""
    key = loose(text)

    def texts(entity):
        return [entity["id"], entity["name"], entity.get("note", ""), *entity.get("aliases", [])]

    return [entity for entity in entities if key and any(key in loose(value) for value in texts(entity))]


def named(entities, text, key):
    """Entities with a name or alias equal to text under key."""
    wanted = key(text)
    return [e for e in entities if wanted and wanted in {key(value) for value in [e["name"], *e.get("aliases", [])]}]


def resolve(entities, text):
    """Find one entity by exact id, or by name or alias under name_key.

    Commands that act, such as remove or link, must never guess: the loose form would turn 'C++' into 'C'. A loose
    match is only offered as a suggestion, for the caller to confirm with an id.
    """
    for entity in entities:
        if entity["id"] == text:
            return entity
    found = named(entities, text, name_key)
    if len(found) > 1:
        raise GraphError(f"{text!r} matches more than one entity, so use an id: {', '.join(e['id'] for e in found)}")
    if found:
        return found[0]  # pragma: no mutate (one entity is left after the check above, so any index agrees)
    near = named(entities, text, loose)
    if near:
        raise GraphError(f"no entity is named {text!r}; did you mean {', '.join(e['id'] for e in near)}? Use its id")
    raise GraphError(f"no entity matches {text!r}; try the search command")


def adjacency(relations):
    links: dict[str, list] = {}
    for relation in relations:
        links.setdefault(relation["from"], []).append(("out", relation, relation["to"]))
        links.setdefault(relation["to"], []).append(("in", relation, relation["from"]))
    return links


def neighbours(relations, start, depth=1):
    """Return (distance, direction, relation, other id) for connections within depth."""
    links = adjacency(relations)
    reached = {start}
    level = [start]
    found = []
    for distance in range(1, depth + 1):
        following = []
        for current in level:
            for direction, relation, other in links.get(current, []):
                found.append((distance, direction, relation, other))
                if other not in reached:
                    reached.add(other)
                    following.append(other)
        level = following
    return first_per_relation(found)


def first_per_relation(found):
    """Keep the first, and so nearest, of each relation, which a search reaches from both ends."""
    seen = set()
    kept = []
    for item in found:
        relation = item[2]
        key = (relation["from"], relation["rel"], relation["to"])
        if key not in seen:
            seen.add(key)
            kept.append(item)
    return kept


def search_tree(links, start, end):
    """Breadth-first search from start until end is reached: each node's (parent, direction, relation)."""
    previous: dict = {start: None}  # each node's (parent, direction, relation); None for start
    queue = deque([start])
    while queue and end not in previous:
        current = queue.popleft()
        for direction, relation, other in links.get(current, []):
            if other not in previous:
                previous[other] = (current, direction, relation)
                queue.append(other)
    return previous


def shortest_path(relations, start, end):
    """Return the shortest list of (direction, relation, other id), ignoring direction."""
    previous = search_tree(adjacency(relations), start, end)
    if end not in previous:
        return None
    steps: list[tuple] = []
    node = end
    while (step := previous[node]) is not None:
        parent, direction, relation = step
        steps.append((direction, relation, node))
        node = parent
    return steps[::-1]


ARROWS = {"out": "->", "in": "<-"}


def describe(relation, direction, other_name):
    arrow = ARROWS[direction]
    return f"{arrow} {relation['rel']} {arrow} {other_name}  [{relation['source']}; {relation['status']}]"


def names_document(source):
    return bool(DOCUMENT.search(source))


def unsourced(relation):
    """A relation marked verified or reported whose source names no document it could have been checked against."""
    return relation["status"] in CHECKED and not names_document(relation["source"])


def checked_load(directory):
    entities, relations = load(directory)
    errors = validate(entities, relations)
    if errors:
        raise GraphError("invalid graph:\n" + "\n".join(f"  {error}" for error in errors))
    return entities, relations


def wrong_ends(rel, start_type, end_type):
    """Why rel can't join an entity of start_type to one of end_type, or an empty string if it can."""
    starts, ends = RELATION_ENDS[rel]
    if start_type in starts and end_type in ends:
        return ""
    return f"{rel} goes from {kinds(starts)} to {kinds(ends)}, not {start_type} to {end_type}"


def kinds(types):
    """The entity types, for a message: the works as one phrase rather than a list of seven."""
    if types == WORKS:
        return f"any type except {' and '.join(sorted(PEOPLE))}"
    return " or ".join(sorted(types))


def mistyped(entities, relations):
    """Each relation that joins entity types its relation can't, with the reason."""
    types = {entity["id"]: entity["type"] for entity in entities}
    found = [(r, wrong_ends(r["rel"], types[r["from"]], types[r["to"]])) for r in relations]
    return [(relation, why) for relation, why in found if why]


def unlinked(entities, relations):
    """Entities other than papers with no link at all. A paper may wait in the reading list before it is extracted."""
    ends = {relation["from"] for relation in relations} | {relation["to"] for relation in relations}
    return [entity for entity in entities if entity["type"] not in MAY_STAND_ALONE and entity["id"] not in ends]


def authored(relations):
    """The ids of the entities that have an authored-by link."""
    # pragma: no mutate below: no relation name sorts before authored-by, so `<=` acts the same as `==`.
    return {relation["from"] for relation in relations if relation["rel"] == "authored-by"}  # pragma: no mutate


def authorless(entities, relations):
    """Papers with no authored-by link, unless they say why they have none, such as an anonymous submission."""
    written = authored(relations)
    return [e for e in entities if e["type"] == "paper" and e["id"] not in written and not reason_for_no_authors(e)]


def without_authors_by_reason(entities, relations):
    """Papers with no authors that give a reason, so validate can show each reason for a check by eye."""
    written = authored(relations)
    return [e for e in entities if e["type"] == "paper" and e["id"] not in written and reason_for_no_authors(e)]


def drop_outdated_reasons(entities, relations):
    """A paper that now has an author no longer needs its reason for having none, such as one published after review."""
    written = authored(relations)
    for entity in entities:
        if entity["id"] in written:
            entity.pop("no_authors", None)


def reason_for_no_authors(entity):
    """The reason a paper gives for having no authors, or an empty string. Blank or invisible text is no reason."""
    reason = entity.get("no_authors", "")
    return reason.strip() if shows_text(reason) else ""


def shows_text(text):
    """Whether text has a character that shows: not only spaces, controls, or invisible format characters."""
    return any(unicodedata.category(char)[0] not in "CZ" for char in text)


def report(found, heading, line, advice):
    """Print one kind of finding from validate: a heading with the count, one line for each, and how to fix them."""
    if found:
        print(heading)
        for item in found:
            print(f"  {line(item)}")
        print(advice)


def cmd_validate(args):
    entities, relations = checked_load(args.data)
    # Not load errors: an old link must not lock the user out of the graph, so these are listed here to be fixed.
    found = [relation for relation in relations if unsourced(relation)]
    wrong = mistyped(entities, relations)
    alone = unlinked(entities, relations)
    anonymous = authorless(entities, relations)
    if not found and not wrong and not alone and not anonymous:
        print(f"OK: {len(entities)} entities, {len(relations)} relations")
        show_reasons(entities, relations)
        return 0
    print(f"checked: {len(entities)} entities, {len(relations)} relations")
    report(
        found,
        f"found {count(len(found), 'verified or reported link')} with no document it was checked against:",
        lambda r: f"{r['from']} {r['rel']} {r['to']}  [{r['source']}]",
        f"For each, unlink it and link it again: {SOURCE_FIX}.",
    )
    report(
        wrong,
        f"found {count(len(wrong), 'link')} between entity types its relation can't join:",
        lambda pair: f"{pair[0]['from']} {pair[0]['rel']} {pair[0]['to']}  ({pair[1]})",
        "For each, unlink it, then link the right entities or use another relation.",
    )
    report(
        alone,
        f"found {count(len(alone), 'entity', 'entities')} with no links:",
        lambda entity: f"{entity['id']}  {entity['name']}",
        "For each, link it to the paper it came from, or remove it if it was added by mistake.",
    )
    report(
        anonymous,
        f"found {count(len(anonymous), 'paper')} with no authors:",
        lambda entity: f"{entity['id']}  {entity['name']}",
        "For each, add its authors as the add skill does, from Semantic Scholar or from the paper itself. If it has "
        "none to record, such as an anonymous submission, say why with update --no-authors REASON.",
    )
    show_reasons(entities, relations)
    return 1


def show_reasons(entities, relations):
    """List each paper that gives a reason instead of authors, so a reason such as "unknown" is seen at every check.

    The reason is printed as a JSON string, on one line with any control or invisible characters escaped.
    """
    papers = without_authors_by_reason(entities, relations)
    if papers:
        print(f"{count(len(papers), 'paper')} with a reason instead of authors (check that each reason holds):")
        for entity in papers:
            print(f"  {entity['id']}  {shown_reason(reason_for_no_authors(entity))}")


def shown_reason(reason):
    """The reason as a JSON string, cut to REASON_SHOWN characters so a long one doesn't flood every check."""
    if len(reason) <= REASON_SHOWN:
        return json.dumps(reason)
    return f"{json.dumps(reason[:REASON_SHOWN])} and {len(reason) - REASON_SHOWN} more characters"


def cmd_stats(args):
    entities, relations = checked_load(args.data)
    print(f"{len(entities)} entities, {len(relations)} relations")
    for name, count in sorted(Counter(entity["type"] for entity in entities).items()):
        print(f"  {name}: {count}")
    print("relations:")
    for name, count in sorted(Counter(relation["rel"] for relation in relations).items()):
        print(f"  {name}: {count}")
    return 0


def paper_counts(entities, relations):
    """How many papers each entity is linked to, in either direction, by id. An entity with none counts 0."""
    papers = {entity["id"] for entity in entities if entity["type"] == "paper"}
    linked: dict[str, set] = {}
    for relation in relations:
        for one, other in ((relation["from"], relation["to"]), (relation["to"], relation["from"])):
            if other in papers:
                linked.setdefault(one, set()).add(other)
    return Counter({key: len(value) for key, value in linked.items()})


def listed(entities, relations, kind=None, paper=None):
    """The entities of a type, or those linked to a paper, or both, the most linked to papers first, then by name. The
    papers linked to a paper are its citations, not what it gave, so they are left out unless the type asks for them."""
    found = [entity for entity in entities if kind in (None, entity["type"])]
    if paper:
        near = {other for _, _, _, other in neighbours(relations, paper["id"])}
        found = [entity for entity in found if entity["id"] in near and (kind or entity["type"] != "paper")]
    counts = paper_counts(entities, relations)
    by_name = sorted(found, key=lambda entity: (entity["name"].casefold(), entity["id"]))
    return sorted(by_name, key=lambda entity: counts[entity["id"]], reverse=True)  # stable, so ties stay by name


def listing_line(entity, papers):
    aliases = labels(entity)[1:]
    return (
        f"{entity['id']}  {entity['name']}"
        + (f"  (also {', '.join(aliases)})" if aliases else "")
        + f"  [{count(papers, 'paper')}]"
    )


def print_type_counts(entities):
    print(f"{count(len(entities), 'entity', 'entities')}; list --type TYPE shows the ones of a type")
    for name, number in sorted(Counter(entity["type"] for entity in entities).items()):
        print(f"  {name}: {number}")


def print_listed(found, counts, everything):
    """The lines of list, cut after LIST_SHOWN of them unless everything is asked for, so a type with hundreds of
    entities, such as authors, doesn't flood the context."""
    shown = found if everything else found[:LIST_SHOWN]
    for entity in shown:
        print(listing_line(entity, counts[entity["id"]]))
    if not found:
        print("no entities match")
    if found[len(shown) :]:
        print(f"... and {len(found) - len(shown)} more; add --paper or search to narrow, or --all to list every one")


def cmd_list(args):
    entities, relations = checked_load(args.data)
    if not (args.type or args.paper):
        print_type_counts(entities)
        return 0
    paper = resolve(entities, args.paper) if args.paper else None
    if paper and paper["type"] != "paper":
        raise GraphError(f"{paper['id']} is not a paper: --paper takes a paper")
    print_listed(listed(entities, relations, args.type, paper), paper_counts(entities, relations), args.all)
    return 0


def standing_note(entity):
    """A paper's saved citation count and when it was checked, so a paper list can reuse it without a request."""
    standing = entity.get("standing")
    if not standing:
        return ""
    counts = f"{count(standing['citations'], 'citation')}" if "citations" in standing else "no citation data"
    return f"  [{counts}, checked {standing['checked']}]"


def cmd_search(args):
    entities, _ = checked_load(args.data)
    matches = search(entities, args.text)
    for entity in matches:
        print(f"{entity['id']}  {entity['name']}{standing_note(entity)}")
    if not matches:
        print(f"no matches for {args.text!r}", file=sys.stderr)
        return 1
    return 0


def cmd_neighbours(args):
    entities, relations = checked_load(args.data)
    names = {entity["id"]: entity["name"] for entity in entities}
    start = resolve(entities, args.entity)
    print(f"{start['name']} ({start['id']})")
    for distance, direction, relation, other in neighbours(relations, start["id"], args.depth):
        print(f"  {distance}: {describe(relation, direction, names[other])}")
    return 0


def cmd_path(args):
    entities, relations = checked_load(args.data)
    names = {entity["id"]: entity["name"] for entity in entities}
    start, end = resolve(entities, args.start), resolve(entities, args.end)
    steps = shortest_path(relations, start["id"], end["id"])
    if steps is None:
        # In quotes, so the debug log leaves the names out: an insight's name is the user's own words.
        print(f"no path between {start['name']!r} and {end['name']!r}", file=sys.stderr)
        return 1
    print(start["name"])
    for direction, relation, other in steps:
        print(f"  {describe(relation, direction, names[other])}")
    return 0


def save(directory, entities, relations):
    """Validate the whole graph, then replace both files. Nothing is written if it's invalid."""
    drop_outdated_reasons(entities, relations)
    errors = validate(entities, relations)
    if errors:
        raise GraphError("change refused, the graph would be invalid:\n" + "\n".join(f"  {e}" for e in errors))
    # Write both new files in full, then mark the change as complete, then swap them in. If this is
    # interrupted, recover() either finishes the swap (marker present) or discards the new files.
    for name, records in zip(FILES, (entities, relations)):
        with open(directory / f"{name}.tmp", "w", encoding="utf-8") as handle:
            handle.write("".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records))
            handle.flush()
            os.fsync(handle.fileno())
    (directory / COMMIT_FILE).write_text("", encoding="utf-8")
    for name in FILES:
        os.replace(directory / f"{name}.tmp", directory / name)
    (directory / COMMIT_FILE).unlink()


def recover(directory):
    """Finish a save that was interrupted after it was marked complete, or discard one that wasn't."""
    marker = directory / COMMIT_FILE
    for name in FILES:
        temporary = directory / f"{name}.tmp"
        if temporary.exists():
            if marker.exists():
                os.replace(temporary, directory / name)
            else:
                temporary.unlink()
    marker.unlink(missing_ok=True)


# Written inline because mypy only understands platform checks in this form. On the system that runs it, a changed
# comparison mostly picks the same branch, so the line is marked.
if sys.platform == "win32":  # pragma: no mutate
    import msvcrt

    def try_lock(handle):
        """Try to take an exclusive operating-system lock on the file. True if it was taken."""
        try:
            handle.seek(0)  # pragma: no mutate (Windows only: never runs in a Linux mutation run)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)  # pragma: no mutate (Windows only)
        except OSError:  # pragma: no mutate (Windows only)
            return False  # pragma: no mutate (Windows only)
        return True  # pragma: no mutate (Windows only)

    def unlock(handle):
        handle.seek(0)  # pragma: no mutate (Windows only)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)  # pragma: no mutate (Windows only)

else:
    import fcntl

    # Marked alone: the two flags share no bits, so `+` and `^` give the same number as `|`.
    EXCLUSIVE_NOW = fcntl.LOCK_EX | fcntl.LOCK_NB  # pragma: no mutate

    def try_lock(handle):
        """Try to take an exclusive operating-system lock on the file. True if it was taken."""
        try:
            fcntl.flock(handle.fileno(), EXCLUSIVE_NOW)
        except OSError:
            return False
        return True

    def unlock(handle):
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def file_lock(path, wait, busy_message):
    """Hold a lock on a file for the block. The system drops it if the process dies, so it can't go stale."""
    deadline = time.monotonic() + wait
    with open(path, "a+b") as handle:
        while not try_lock(handle):
            if time.monotonic() > deadline:
                raise GraphError(busy_message)
            time.sleep(0.1)  # pragma: no mutate (a polling interval, a tuning value)
        try:
            yield
        finally:
            unlock(handle)


@contextlib.contextmanager
def locked(directory):
    """Let one graph command at a time read and change the files, across windows and processes."""
    path = directory / LOCK_FILE
    busy = f"another graph command is still running ('{path}'). Try again shortly"
    with file_lock(path, LOCK_WAIT, busy):
        recover(directory)
        yield


def parse_ids(pairs):
    ids = {}
    for pair in pairs:
        kind, _, value = pair.partition("=")
        if kind not in EXTERNAL_ID_KINDS or not value.strip():
            raise GraphError(f"--id must be KIND=VALUE with KIND one of {sorted(EXTERNAL_ID_KINDS)}: {pair!r}")
        ids[kind] = value.strip()
    return ids


def merge_ids(entity, ids):
    current = entity.setdefault("ids", {})
    for kind, value in ids.items():
        if kind in current and id_key(current[kind], kind) != id_key(value, kind):
            raise GraphError(f"{entity['id']} already has {kind} id {current[kind]!r}, not {value!r}")
        current[kind] = value
    if not current:
        del entity["ids"]


def add_aliases(entity, aliases):
    taken = {name_key(label) for label in [entity["name"], *entity.get("aliases", [])]}
    for alias in aliases:
        if name_key(alias) not in taken:
            entity.setdefault("aliases", []).append(alias)
            taken.add(name_key(alias))


def describe_candidate(entity, reasons):
    return f"  {entity['id']}  {entity['name']}  ({', '.join(reasons)})"


def check_no_authors(entity_type, reason):
    """Refuse a reason for no authors on anything but a paper, or one that is blank."""
    if reason is None:
        return
    if entity_type != "paper":
        raise GraphError(f"--no-authors is for a paper, not a {entity_type}")
    if not shows_text(reason):
        raise GraphError("--no-authors needs a reason, such as 'anonymous submission under review'")


def new_entity(args, entities):
    """The entity that add would create, from its arguments."""
    entity_id = f"{args.type}:{args.slug}" if args.slug else free_id(entities, f"{args.type}:{slugify(args.name)}")
    check_no_authors(args.type, args.no_authors)
    new = {"id": entity_id, "type": args.type, "name": args.name, "aliases": []}
    add_aliases(new, args.alias)
    for field in DETAILS:
        if getattr(args, field):
            new[field] = getattr(args, field)
    merge_ids(new, parse_ids(args.id))
    distinct = [resolve(entities, text)["id"] for text in args.distinct]
    if distinct:
        new["distinct_from"] = distinct
    return new


def checked_link(first, rel, second, source, status):
    """The (start, rel, end) ids of a link between two entities, after the checks that link and add both make."""
    start, end = first["id"], second["id"]
    why = wrong_ends(rel, first["type"], second["type"])
    if why:
        raise GraphError(f"can't link {start} {rel} {end}: {why}")
    if unsourced({"source": source, "status": status}):
        raise GraphError(f"a verified or reported link must name the document it was checked against: {SOURCE_FIX}")
    return start, rel, end


class LinkAction(argparse.Action):
    """Collect every --link-to and --link-from of add in one list, in the order they were given, each as
    (whether the link starts at the new entity, *the two values given)."""

    from_new = False

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, [*(getattr(namespace, self.dest) or []), (self.from_new, *values)])


class LinkToAction(LinkAction):
    from_new = True


def per_link(values, count, flag):
    """One value for each of count links, in the order the links were given. One value never stands for several
    links: a status or a source that fits one link says too much about another."""
    if not values:
        raise GraphError("every link needs --source and --status, as link does")
    if len(values) not in (count,):
        raise GraphError(f"give {flag} once for each of the {count} links, in order; it was given {len(values)} times")
    return values


def refuse_repeats(links):
    """Refuse a link given twice, which could carry two sources or two statuses: give it once, with the one to keep."""
    seen = set()
    for made in links:
        if made[:3] in seen:
            raise GraphError(f"{' '.join(made[:3])} is given twice; give it once, with the source and status to keep")
        seen.add(made[:3])


def without_links(new):
    """What add saves when it is given no link: nothing for a paper, which may wait in the reading list until it is
    read, and a refusal for any other entity, so that nothing is saved without a link to where it came from."""
    if new["type"] in MAY_STAND_ALONE:
        return []
    raise GraphError(
        f"a new {new['type']} needs its first link, such as {FIRST_LINK_EXAMPLE.get(new['type'], PROPOSED)},"
        " with --source and --status. Link it to the paper it came from"
    )


def one_link(entities, new, link, source, status):
    """(start, rel, end, source, status) of one --link-to or --link-from of the new entity, after its checks."""
    from_new, one, two = link
    rel, other = (one, two) if from_new else (two, one)
    if rel not in RELATION_TYPES:
        raise GraphError(f"unknown relation {rel!r}: use one of {', '.join(sorted(RELATION_TYPES))}")
    ends = (new, resolve(entities, other)) if from_new else (resolve(entities, other), new)
    return (*checked_link(ends[0], rel, ends[1], source, status), source, status)


def links_of(args, entities, new):
    """Every link that add saves with the new entity, as (start, rel, end, source, status). Empty for a paper added
    alone.

    Each link takes its own --source and --status, in the order given. All are checked before anything is saved.
    """
    given = args.links or []
    if not given:
        return without_links(new)
    sources, statuses = per_link(args.source, len(given), "--source"), per_link(args.status, len(given), "--status")
    found = [one_link(entities, new, link, *rest) for link, *rest in zip(given, sources, statuses)]
    refuse_repeats(found)
    return found


def report_possible_duplicates(found):
    print("possible duplicates:", file=sys.stderr)
    for entity, reasons, _ in found:
        print(describe_candidate(entity, reasons), file=sys.stderr)
    print(
        "If it is one of these, use update on it instead. If it is different from all of them,"
        " run add again with --distinct for each.",
        file=sys.stderr,
    )


def cmd_add(args):
    entities, relations = checked_load(args.data)
    new = new_entity(args, entities)
    links = links_of(args, entities, new)  # before the duplicate check, so a wrong link is found on the first try
    if args.no_authors and any(made[:2] == (new["id"], "authored-by") for made in links):
        raise GraphError("a paper added with its author needs no --no-authors; leave it out")
    found = candidates(entities, new)
    # Counts only, for the debug log: many --distinct right after a hold can mean candidates marked in bulk.
    debuglog.note(candidates=len(found), distinct=len(args.distinct))
    strong = [describe_candidate(entity, reasons) for entity, reasons, is_strong in found if is_strong]
    if strong:
        raise GraphError(
            "already in the graph:\n"
            + "\n".join(strong)
            + "\nIf it is the same thing, use update to add aliases or ids."
            " If it is a different thing with the same name, as can happen with authors, run add again with --distinct."
        )
    if found:
        report_possible_duplicates(found)
        return 3
    taken = next((entity for entity in entities if entity["id"] == new["id"]), None)
    if taken:  # only an explicit --slug can be taken: a generated id is always free
        raise GraphError(f"{new['id']} is already used by {taken['name']!r}; pick another --slug")
    saved = [made for made in links if link(relations, *made)]
    save(args.data, entities + [new], relations)
    print(f"added {new['id']}" + (" and linked " + "; ".join(" ".join(made[:3]) for made in saved) if saved else ""))
    return 0


def cmd_update(args):
    entities, relations = checked_load(args.data)
    entity = resolve(entities, args.entity)
    check_no_authors(entity["type"], args.no_authors)
    if args.no_authors and entity["id"] in authored(relations):
        raise GraphError(f"{entity['id']} has authors already; unlink them first if they are wrong")
    add_aliases(entity, args.alias)
    merge_ids(entity, parse_ids(args.id))
    for field in DETAILS:
        if getattr(args, field):
            entity[field] = getattr(args, field)
    for text in args.distinct:
        other = resolve(entities, text)["id"]
        if other not in entity.setdefault("distinct_from", []):
            entity["distinct_from"].append(other)
    save(args.data, entities, relations)
    print(f"updated {entity['id']}")
    return 0


def link(relations, start, rel, end, source, status):
    """Add a relation unless the same one exists. Return True if it was added."""
    if any((r["from"], r["rel"], r["to"]) == (start, rel, end) for r in relations):
        return False
    relations.append({"from": start, "rel": rel, "to": end, "source": source, "status": status})
    return True


def stronger(status, than):
    return STRENGTH.index(status) > STRENGTH.index(than)


def cmd_link(args):
    """Add a link. If it exists with a weaker status, such as a reported claim since checked in the study that made it,
    take the new status and source. A weaker or equal status changes nothing, so a link is never downgraded."""
    entities, relations = checked_load(args.data)
    first, second = resolve(entities, args.start), resolve(entities, args.end)
    start, rel, end = checked_link(first, args.rel, second, args.source, args.status)
    found = next((r for r in relations if (r["from"], r["rel"], r["to"]) == (start, rel, end)), None)
    if found is None:
        link(relations, start, rel, end, args.source, args.status)
        done = f"linked {start} {rel} {end}"
    elif stronger(args.status, found["status"]):
        done = f"upgraded {start} {rel} {end} from {found['status']} to {args.status}"
        found.update(source=args.source, status=args.status)
    else:
        print(f"already linked: {start} {rel} {end}, {found['status']} from {found['source']}")
        return 0
    save(args.data, entities, relations)
    print(done)
    return 0


def warn_left_alone(entities, before, after):
    """Warn about each entity that the change from the relations before to the relations after left with no links.

    The change is valid, so it still succeeds; the warning is so the entity isn't left floating unnoticed.
    """
    already = {entity["id"] for entity in unlinked(entities, before)}
    for entity in unlinked(entities, after):
        if entity["id"] not in already:
            print(
                f"warning: {entity['id']} now has no links: link it to the paper it came from, or remove it",
                file=sys.stderr,
            )


def cmd_unlink(args):
    entities, relations = checked_load(args.data)
    start, end = resolve(entities, args.start)["id"], resolve(entities, args.end)["id"]
    target = (start, args.rel, end)
    if target not in {(r["from"], r["rel"], r["to"]) for r in relations}:
        raise GraphError(f"no relation {start} {args.rel} {end}")
    kept = [r for r in relations if (r["from"], r["rel"], r["to"]) != target]
    save(args.data, entities, kept)
    print(f"unlinked {start} {args.rel} {end}")
    warn_left_alone(entities, relations, kept)
    return 0


def cmd_remove(args):
    entities, relations = checked_load(args.data)
    entity = resolve(entities, args.entity)
    target = entity["id"]
    kept = list(entities)
    kept.remove(entity)
    for other in kept:
        if target in other.get("distinct_from", []):
            other["distinct_from"].remove(target)
            if not other["distinct_from"]:
                del other["distinct_from"]
    links = [r for r in relations if target not in (r["from"], r["to"])]
    save(args.data, kept, links)
    print(f"removed {target} and {len(relations) - len(links)} relations")
    warn_left_alone(kept, relations, links)
    return 0


def merge(entities, relations, keep, drop):
    """Fold the entity drop into keep: names, aliases, ids, and every relation. Returns the new lists."""
    keep_id, drop_id = keep["id"], drop["id"]
    if keep is drop:  # pragma: no mutate (two different entities never compare equal, so == agrees)
        raise GraphError("merge needs two different entities of the same type")
    if keep["type"] != drop["type"]:
        raise GraphError("merge needs two different entities of the same type")
    if marked_distinct(keep, drop):
        raise GraphError(f"{keep_id} and {drop_id} were checked and marked as distinct, so they can't be merged")
    absorb(keep, drop)
    kept = list(entities)
    kept.remove(drop)
    for entity in kept:
        repoint_distinct(entity, keep_id, drop_id)
    return kept, merged_relations(relations, keep_id, drop_id)


def absorb(keep, drop):
    """Give keep the distinct marks, ids, names, and details of drop."""
    for other in drop.get("distinct_from", []):
        if other not in keep.setdefault("distinct_from", []):
            keep["distinct_from"].append(other)
    merge_ids(keep, drop.get("ids", {}))
    add_aliases(keep, [drop["name"], *drop.get("aliases", [])])
    for field in DETAILS:
        if field in drop and field not in keep:
            keep[field] = drop[field]
    if "standing" in drop and drop["standing"]["checked"] > keep.get("standing", {}).get("checked", ""):
        keep["standing"] = drop["standing"]


def repoint_distinct(entity, keep_id, drop_id):
    """Make distinct marks that named drop name keep, without duplicates or marks on itself."""
    others = [keep_id if o == drop_id else o for o in entity.get("distinct_from", [])]
    others = list(dict.fromkeys(others))  # a mark on the entity itself can't arise: the save would refuse it
    if others:
        entity["distinct_from"] = others
    else:
        entity.pop("distinct_from", None)


def repoint(relation, keep_id, drop_id):
    ends = {end: keep_id if relation[end] == drop_id else relation[end] for end in ("from", "to")}
    return {**relation, **ends}


def merged_relations(relations, keep_id, drop_id):
    """The relations with drop replaced by keep, dropping loops and keeping one of each, the strongest status first."""
    merged: dict[tuple, dict] = {}
    for relation in (repoint(r, keep_id, drop_id) for r in relations):
        key = (relation["from"], relation["rel"], relation["to"])
        if relation["from"] == relation["to"]:
            continue
        if key not in merged or stronger(relation["status"], merged[key]["status"]):
            merged[key] = relation
    return list(merged.values())


def cmd_merge(args):
    entities, relations = checked_load(args.data)
    keep, drop = resolve(entities, args.keep), resolve(entities, args.drop)
    entities, relations = merge(entities, relations, keep, drop)
    save(args.data, entities, relations)
    print(f"merged {drop['id']} into {keep['id']}")
    return 0


def cmd_dupes(args):
    entities, _ = checked_load(args.data)
    found = dupes(entities)
    for a, b, reasons in found:
        print(f"{a['id']}  <->  {b['id']}  ({', '.join(reasons)})")
    if not found:
        print("no likely duplicates")
    return 0


def cmd_islands(args):
    entities, relations = checked_load(args.data)
    found = islands(entities, relations)
    for entity in found:
        print(f"{entity['id']}  {entity['name']}")
    if not found:
        print("every paper has extracted entities")
    return 0


def is_text(value):
    """Whether an id from a server's answer is usable: text with something in it. Anything else would be refused
    when it is saved, and one such record would then cost every other record in the file its counts."""
    return isinstance(value, str) and bool(value.strip())


def s2_keys(paper):
    """Identifier keys for a paper record from the scholar client. A record that isn't an object, or whose
    externalIds isn't one, has none, as the answer of a server can hold anything."""
    keys: set[tuple[str, ...]] = set()
    if not isinstance(paper, dict):
        return keys
    if is_text(paper.get("paperId")):
        keys.add(("s2", id_key(paper["paperId"], "s2")))
    external = paper.get("externalIds")
    for name, kind in (("ArXiv", "arxiv"), ("DOI", "doi")):
        value = external.get(name) if isinstance(external, dict) else None
        if is_text(value):
            keys.add((kind, id_key(value, kind)))
    return keys


def cites(entities, relations, paper_id, record):
    """Add cites relations between this paper and graph papers found in its references and citations."""
    index = {key: e["id"] for e in entities if is_paper(e) for key in external_keys(e)}
    added = []
    for edge, start, end in citation_pairs(index, paper_id, record):
        if link(relations, start, "cites", end, CITATION_SOURCES[edge], "verified"):
            added.append((start, end))
    return added


def citation_pairs(index, paper_id, record):
    """(edge, citing id, cited id) for each reference or citation that is a paper in the graph."""
    for edge in CITATION_SOURCES:
        for match in papers_in_graph(index, record.get(edge) or []):
            if match != paper_id:  # pragma: no mutate (the paper's own id is the very string it matches)
                yield citation_edge(edge, paper_id, match)


def citation_edge(edge, paper_id, match):
    """(edge, citing id, cited id): a paper cites its references, and its citations cite it."""
    return (edge, paper_id, match) if edge in OUTGOING else (edge, match, paper_id)


def papers_in_graph(index, papers):
    """The graph id of each Semantic Scholar paper record that matches a paper in the graph."""
    for paper in papers if isinstance(papers, list) else []:
        match = next((index[key] for key in s2_keys(paper) if key in index), None)
        if match:
            yield match


def read_citations(file):
    """The saved output of s2.py paper ID --references --citations."""
    try:
        record = json.loads(Path(file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise GraphError(f"can't read '{file}': {err}") from None
    if not isinstance(record, dict) or ("references" not in record and "citations" not in record):
        raise GraphError("expected the output of: s2.py paper ID --references --citations")
    return record


def adopt_s2_id(paper, record):
    """Give the paper the Semantic Scholar id from the record, if it has none yet."""
    if "s2" not in dict(external_keys(paper)) and "s2" in dict(s2_keys(record)):
        merge_ids(paper, {"s2": record["paperId"]})


def today():
    return datetime.date.today().isoformat()


def set_standing(paper, record):
    """Copy the paper's citation counts, venue, and year from a Semantic Scholar record. True if it had counts."""
    if type(record.get("citationCount")) is not int:  # pragma: no mutate (types are unique, so != agrees)
        return False
    standing = {"citations": record["citationCount"]}
    for field, key, kind in (
        ("influential", "influentialCitationCount", int),
        ("venue", "venue", str),
        ("year", "year", int),
    ):
        # pragma: no mutate below: types are unique objects, and so is the empty string, so `==` agrees with `is`.
        if type(record.get(key)) is kind and record[key] != "":  # pragma: no mutate
            standing[field] = record[key]
    paper["standing"] = {**standing, "checked": today()}
    return True


def describe_standing(paper):
    standing = paper["standing"]
    return f"{paper['id']}: {standing['citations']} citations, checked {standing['checked']}"


def cmd_cites(args):
    entities, relations = checked_load(args.data)
    paper = resolve(entities, args.paper)
    if not is_paper(paper):
        raise GraphError(f"{paper['id']} is not a paper")
    record = read_citations(args.file)
    adopt_s2_id(paper, record)
    added = cites(entities, relations, paper["id"], record)
    has_standing = set_standing(paper, record)
    save(args.data, entities, relations)
    for start, end in added:
        print(f"linked {start} cites {end}")
    print(f"{len(added)} citation links added")
    if has_standing:
        print(f"standing: {describe_standing(paper)}")
    return 0


def read_batch(file):
    """The saved output of s2.py batch, {"papers": [...]}, or of s2.py paper, one record, as a list of records."""
    try:
        records = json.loads(Path(file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise GraphError(f"can't read '{file}': {err}") from None
    if not isinstance(records, dict):
        raise GraphError("expected the output of: s2.py batch ID...")
    records = records.get("papers", [records])
    if not isinstance(records, list) or not all(isinstance(record, dict) for record in records):
        raise GraphError("expected the output of: s2.py batch ID...")
    return records


def count(number, word, plural=""):
    return f"{number} {word if number == 1 else plural or word + 's'}"


def requested_keys(record):
    """The key of the id that was asked about. A paper Semantic Scholar doesn't know comes back with nothing else."""
    asked = str(record.get("requestedId") or "")
    kind, _, value = asked.partition(":")
    if kind in ("ARXIV", "DOI") and value:
        return {(kind.lower(), id_key(value, kind.lower()))}
    return {("s2", id_key(asked))} if asked else set()


def mark_checked(paper):
    """Note that Semantic Scholar had no counts for the paper, so it isn't asked again until the check is old.
    Counts saved earlier are kept."""
    if "citations" not in paper.get("standing", {}):
        paper["standing"] = {"checked": today()}


def find_paper(index, record):
    """The graph paper a Semantic Scholar record describes, or None if it isn't in the graph."""
    return next((index[key] for key in s2_keys(record) | requested_keys(record) if key in index), None)


def save_counts(paper, record):
    """Save the record's counts on the paper. Returns False if the record had none."""
    if set_standing(paper, record):
        adopt_s2_id(paper, record)
        return True
    mark_checked(paper)
    return False


def apply_standing(entities, relations, records):
    """Save each record's counts, and link the paper to the graph papers in its reference list. Returns how many
    papers were updated, had no counts, or matched no paper in the graph, how many records came with a reference
    list, and how many citation links they added; and the papers that had no counts."""
    index = {key: e for e in entities if is_paper(e) for key in external_keys(e)}
    results: Counter[str] = Counter()
    without = []
    for record in records:
        paper = find_paper(index, record)
        if paper is None:
            results["unmatched"] += 1
            continue
        counted = save_counts(paper, record)
        results["updated" if counted else "no counts"] += 1
        if not counted:
            without.append(paper)
        if isinstance(record.get("references"), list):
            results["with references"] += 1
            results["links"] += len(cites(entities, relations, paper["id"], record))
    return results, without


def standing_summary(results):
    summary = [f"{count(results['updated'], 'paper')} updated"]
    if results["no counts"]:
        summary.append(f"{results['no counts']} without citation data")
    if results["with references"]:
        summary.append(f"{count(results['links'], 'citation link')} added")
    summary.append(f"{count(results['unmatched'], 'record')} matched no paper in the graph")
    return ", ".join(summary)


def cmd_standing(args):
    entities, relations = checked_load(args.data)
    results, without = apply_standing(entities, relations, read_batch(args.file))
    save(args.data, entities, relations)
    print(standing_summary(results))
    if without:  # Semantic Scholar may know them under another id: the recap skill looks them up by title
        print("without citation data:")
        for paper in without:
            print(f"  {paper['id']}  {paper['name']}")
    return 0


def lookup_id(paper):
    """The id to look the paper up by on Semantic Scholar, or None if it has none."""
    keys = dict(external_keys(paper))
    for kind, prefix in (("s2", ""), ("arxiv", "ARXIV:"), ("doi", "DOI:")):
        if kind in keys:
            return prefix + keys[kind]
    return None


# Files and folders that steer Claude: the ones Claude Code asks the user about before Claude edits them, and any
# project's CLAUDE.md, .mcp.json, .claude/ settings, and .git/ hooks and config. A shell command that writes a
# file skips those prompts, so standing-due never writes them, in any folder and whatever the case of the name: some
# file systems ignore case.
PROTECTED_FILES = ("lessons.md", "profile.md", "claude.md", ".mcp.json")
PROTECTED_FOLDERS = (".claude", ".git")
# A second temporary folder on Linux and macOS, where the system's own can be elsewhere, such as $TMPDIR on macOS.
# /tmp is only a place a file may be saved, never one the script creates files in, so bandit's B108 does not apply.
OTHER_TEMP_FOLDERS = ("/tmp",)  # nosec B108
ON_WINDOWS = os.name == "nt"  # pragma: no mutate (the platform's value; the tests set it both ways)
REFUSED = "never CLAUDE.md, .mcp.json, lessons.md, profile.md, or a file inside .claude/ or .git/"
# Outside research/, only the kinds of file the skills save: the JSON that a command prints and a list of ids.
TEMP_SUFFIXES = (".json", ".txt")


def savable_in_temp(target):
    """True if target is a kind of file that may be saved in a temporary folder, whatever the case of its suffix."""
    return target.suffix.casefold() in TEMP_SUFFIXES


def steers_claude(target):
    """True if writing the resolved path target could change how Claude, or a tool Claude runs, behaves."""
    return target.name.casefold() in PROTECTED_FILES or any(
        folder.name.casefold() in PROTECTED_FOLDERS for folder in target.parents
    )


def temp_folders():
    """The resolved temporary folders a script may write in: the system's, and /tmp outside Windows."""
    return [
        Path(tempfile.gettempdir()).resolve(),
        *([] if ON_WINDOWS else map(Path.resolve, map(Path, OTHER_TEMP_FOLDERS))),
    ]


def checked_output(path):
    """The resolved path standing-due may write: a file inside the workspace's research/ folder, or one in a
    temporary folder outside the workspace, but never one that steers Claude. The workspace is the current folder or
    the nearest parent with research/user-facts.md, if there is one."""
    target = Path(path).resolve()
    here = Path.cwd().resolve()
    root = next((folder for folder in (here, *here.parents) if (folder / "research" / "user-facts.md").is_file()), None)
    in_research = root is not None and root / "research" in target.parents
    in_temp = any(temp in target.parents for temp in temp_folders()) and (root is None or root not in target.parents)
    if not (in_research or (in_temp and savable_in_temp(target))) or steers_claude(target):
        raise GraphError(
            f"'{path}': write the file inside research/ or in a temporary folder outside the workspace "
            f"(a .json or .txt file there), {REFUSED}"
        )
    return target


def cmd_standing_due(args):
    entities, _ = checked_load(args.data)
    target = checked_output(args.file)
    cutoff = (datetime.date.today() - datetime.timedelta(days=args.days)).isoformat()
    due = [
        lookup_id(e)
        for e in entities
        if is_paper(e) and e.get("standing", {}).get("checked", "") <= cutoff and lookup_id(e)
    ]
    try:
        target.write_text("".join(f"{paper_id}\n" for paper_id in due), encoding="utf-8")
    except OSError as err:
        raise GraphError(f"can't write '{args.file}': {err}") from None
    print(f"{count(len(due), 'paper')} due" if due else "no papers due")
    return 0


class Parser(argparse.ArgumentParser):
    """A parser that takes whole flags only. A shortened flag is refused rather than guessed, and argparse's message
    for an ambiguous one repeats its value, which the debug log would record. Subcommand parsers are made from the
    parser's own class, so they refuse them too."""

    def __init__(self, **kwargs):
        super().__init__(allow_abbrev=False, **kwargs)


def build_parser():
    parser = Parser(description="Query and change the knowledge graph.")
    parser.add_argument(
        "--data",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help="folder with entities.jsonl and relations.jsonl (default: research/graph)",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("validate", help="check the graph files").set_defaults(func=cmd_validate)
    commands.add_parser("stats", help="count entities and relations").set_defaults(func=cmd_stats)

    search_cmd = commands.add_parser("search", help="find entities by text")
    search_cmd.add_argument("text")
    search_cmd.set_defaults(func=cmd_search)

    list_cmd = commands.add_parser("list", help="list entities by type, or those linked to a paper")
    list_cmd.add_argument("--type", choices=sorted(ENTITY_TYPES), help="only entities of this type")
    list_cmd.add_argument("--paper", help="only entities linked to this paper: id, name, or alias")
    list_cmd.add_argument("--all", action="store_true", help=f"list every entity, not the first {LIST_SHOWN}")
    list_cmd.set_defaults(func=cmd_list)

    neighbours_cmd = commands.add_parser("neighbours", help="show an entity's connections")
    neighbours_cmd.add_argument("entity", help="id, name, or alias")
    neighbours_cmd.add_argument("--depth", type=int, default=1)
    neighbours_cmd.set_defaults(func=cmd_neighbours)

    path_cmd = commands.add_parser("path", help="show how two entities connect")
    path_cmd.add_argument("start")
    path_cmd.add_argument("end")
    path_cmd.set_defaults(func=cmd_path)

    dupes_cmd = commands.add_parser("dupes", help="list entities that might be duplicates")
    dupes_cmd.set_defaults(func=cmd_dupes)
    islands_cmd = commands.add_parser("islands", help="list papers with nothing extracted yet")
    islands_cmd.set_defaults(func=cmd_islands)

    def entity_fields(command):
        command.add_argument("--alias", action="append", default=[], help="another name; repeat for more")
        command.add_argument(
            "--id",
            action="append",
            default=[],
            metavar="KIND=VALUE",
            help=f"external id, KIND one of {', '.join(sorted(EXTERNAL_ID_KINDS))}",
        )
        command.add_argument("--url")
        command.add_argument("--note")
        command.add_argument(
            "--no-authors", metavar="REASON", help="why a paper has no author to record, such as anonymous"
        )
        command.add_argument(
            "--distinct",
            action="append",
            default=[],
            metavar="ENTITY",
            help="confirm it is not this possible duplicate; repeat for more",
        )

    add_cmd = commands.add_parser("add", help="add an entity after checking for duplicates")
    add_cmd.add_argument("--type", required=True, choices=sorted(ENTITY_TYPES))
    add_cmd.add_argument("--name", required=True)
    add_cmd.add_argument("--slug", help="id after the type prefix; default: made from the name")
    entity_fields(add_cmd)
    add_cmd.add_argument(
        "--link-to",
        nargs=2,
        action=LinkToAction,
        dest="links",
        metavar=("REL", "ENTITY"),
        help="a link from the new entity: NEW REL ENTITY; repeat for more",
    )
    add_cmd.add_argument(
        "--link-from",
        nargs=2,
        action=LinkAction,
        dest="links",
        metavar=("ENTITY", "REL"),
        help="a link to the new entity: ENTITY REL NEW; repeat for more",
    )
    add_cmd.add_argument(
        "--source",
        action="append",
        default=[],
        help="a link's source, such as ARXIV:2401.00001, section 3: once for each link, in the order of the links",
    )
    add_cmd.add_argument(
        "--status",
        action="append",
        default=[],
        choices=sorted(STATUSES),
        help="a link's status: once for each link, in the order of the links",
    )
    add_cmd.set_defaults(func=cmd_add)

    update_cmd = commands.add_parser("update", help="add aliases, ids, or details to an entity")
    update_cmd.add_argument("entity", help="id, name, or alias")
    entity_fields(update_cmd)
    update_cmd.set_defaults(func=cmd_update)

    link_cmd = commands.add_parser("link", help="add a relation between two entities")
    link_cmd.add_argument("start", help="id, name, or alias")
    link_cmd.add_argument("rel", choices=sorted(RELATION_TYPES))
    link_cmd.add_argument("end", help="id, name, or alias")
    link_cmd.add_argument("--source", required=True, help="where it comes from, such as ARXIV:2401.00001, section 3")
    link_cmd.add_argument("--status", required=True, choices=sorted(STATUSES))
    link_cmd.set_defaults(func=cmd_link)

    unlink_cmd = commands.add_parser("unlink", help="remove one relation")
    unlink_cmd.add_argument("start")
    unlink_cmd.add_argument("rel", choices=sorted(RELATION_TYPES))
    unlink_cmd.add_argument("end")
    unlink_cmd.set_defaults(func=cmd_unlink)

    remove_cmd = commands.add_parser("remove", help="remove an entity and all its relations")
    remove_cmd.add_argument("entity")
    remove_cmd.set_defaults(func=cmd_remove)

    merge_cmd = commands.add_parser("merge", help="fold a duplicate into the entity to keep")
    merge_cmd.add_argument("keep")
    merge_cmd.add_argument("drop")
    merge_cmd.set_defaults(func=cmd_merge)

    cites_cmd = commands.add_parser("cites", help="link a paper to graph papers it cites or is cited by")
    cites_cmd.add_argument("paper", help="id, name, or alias")
    cites_cmd.add_argument("file", help="saved output of: s2.py paper ID --references --citations")
    cites_cmd.set_defaults(func=cmd_cites)

    standing_cmd = commands.add_parser("standing", help="save papers' citation counts from Semantic Scholar")
    standing_cmd.add_argument("file", help="saved output of: s2.py batch ID...")
    standing_cmd.set_defaults(func=cmd_standing)

    due_cmd = commands.add_parser(
        "standing-due", help="write the ids of papers whose standing is missing or old to a file, one per line"
    )
    due_cmd.add_argument("file", help="where to write the ids, for: s2.py batch --ids-file FILE")
    due_cmd.add_argument("--days", type=int, default=30, help="how old a check may be (default: 30)")
    due_cmd.set_defaults(func=cmd_standing_due)

    return parser


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    args = build_parser().parse_args(argv)
    debuglog.note(command=args.command)
    try:
        if not args.data.is_dir():
            raise GraphError(f"graph folder not found: '{args.data}'")
        with locked(args.data):
            return args.func(args)
    except GraphError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no mutate (`is` and `<=` agree for the names a module can have)
    sys.exit(debuglog.run("graph", main, sys.argv[1:]))
