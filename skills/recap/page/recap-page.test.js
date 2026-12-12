// Tests for the wiring in recap.html: its inline script runs against a stub page, with the real
// library and sample data. Run: node --test skills/recap/page/recap-page.test.js
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const HTML = fs.readFileSync(path.join(__dirname, "recap.html"), "utf8");
const LIB = fs.readFileSync(path.join(__dirname, "recap-lib.js"), "utf8");
const DATA = {
  generated: "2026-01-04 10:00",
  papers: [
    {
      added: "2026-01-02",
      title: "A paper",
      id: "ARXIV:2601.00001",
      status: "read",
      rating: "",
      tags: "",
      summary: "",
      url: "",
      graph: "extracted",
    },
  ],
  pins: [],
  insights: [],
  facts: [],
  graph: { entities: [{ id: "paper:x", type: "paper", name: "X", aliases: [] }], relations: [], error: "" },
};

function inlineScript() {
  const start = HTML.lastIndexOf("<script>");
  const end = HTML.lastIndexOf("</script>");
  assert.ok(start !== -1 && end > start, "the page needs an inline script");
  return HTML.slice(start + "<script>".length, end);
}

// A page made of stub elements, created on demand by id.
function stubPage(hash, extra = {}) {
  const elements = new Map();
  const listeners = {};
  const toggled = [];
  function element(id) {
    if (!elements.has(id)) {
      elements.set(id, {
        id,
        innerHTML: "",
        get textContent() {
          return this.text;
        },
        set textContent(value) {
          this.text = value;
          this.children = [];
        },
        text: "",
        children: [],
        hidden: false,
        scrolled: false,
        dataset: { view: id === "graph-view" ? "graph" : id },
        classList: {
          toggle(name, on) {
            toggled.push([id, name, on]);
          },
        },
        closest() {
          return this;
        },
        scrollIntoView() {
          this.scrolled = true;
        },
        value: "0",
        append(...items) {
          this.children.push(...items);
        },
        addEventListener() {},
      });
    }
    return elements.get(id);
  }
  const views = ["activity", "papers", "insights", "pins", "graph-view"].map(element);
  const tabs = ["activity", "papers", "graph"].map((name) => ({
    dataset: { tab: name },
    classList: {
      toggle(cls, on) {
        toggled.push([name, cls, on]);
      },
    },
  }));
  const scrolls = [];
  const context = {
    window: {
      addEventListener(type, fn) {
        listeners[type] = fn;
      },
      scrollTo(...args) {
        scrolls.push(args);
      },
    },
    document: {
      getElementById: (id) => (id === "no-such-thing" ? null : element(id)),
      querySelectorAll: (selector) => (selector === "[data-view]" ? views : tabs),
      createElement: (tag) => ({
        tag,
        className: "",
        textContent: "",
        style: {},
        children: [],
        handlers: {},
        append(...items) {
          this.children.push(...items);
        },
        addEventListener(type, fn) {
          this.handlers[type] = fn;
        },
      }),
      createTextNode: (text) => ({ textContent: text }),
    },
    location: { hash },
    getComputedStyle: () => ({ getPropertyValue: () => "#000" }),
    console,
    ...extra,
  };
  context.window.window = context.window;
  return { context, element, listeners, toggled, scrolls, views };
}

function loadPage(hash, options = {}) {
  const { data, withLibrary, withCytoscape, cytoscape } = {
    data: DATA,
    withLibrary: true,
    withCytoscape: false,
    ...options,
  };
  const stub = withCytoscape ? { cytoscape: () => ({ resize() {} }) } : {};
  const page = stubPage(hash, cytoscape ? { cytoscape } : stub);
  vm.createContext(page.context);
  if (withLibrary) vm.runInContext(LIB, page.context, { filename: "recap-lib.js" });
  page.context.RecapLib = page.context.window.RecapLib;
  page.context.RECAP_DATA = data;
  const script = inlineScript().replace("window.RecapLib", "RecapLib").replace("window.RECAP_DATA", "RECAP_DATA");
  vm.runInContext(script, page.context, { filename: "recap.html" });
  return page;
}

test("the page loads its scripts from its own folder, in the right order", () => {
  const sources = [...HTML.matchAll(/<script src="([^"]+)"/g)].map((m) => m[1]);
  assert.deepEqual(sources, ["cytoscape-3.30.4.min.js", "recap-lib.js", "recap-data.js"]);
});

test("the inline script is valid JavaScript", () => {
  assert.doesNotThrow(() => new vm.Script(inlineScript(), { filename: "recap.html" }));
});

test("the recap fills the tab counts and the views, and shows the first view", () => {
  const page = loadPage("");
  assert.equal(page.element("n-papers").textContent, 1);
  assert.equal(page.element("n-graph").textContent, 1);
  assert.equal(page.element("generated").textContent, "Data from 2026-01-04 10:00");
  assert.match(page.element("recap-views").innerHTML, /id="papers"/);
  assert.equal(page.element("activity").hidden, false);
  assert.equal(page.element("papers").hidden, true);
  assert.deepEqual(page.scrolls.at(-1), [0, 0]);
});

test("an address picks the view, and scrolls to something inside a view", () => {
  const page = loadPage("#papers");
  assert.equal(page.element("papers").hidden, false);
  assert.equal(page.element("activity").hidden, true);
  const paper = loadPage("#p-ARXIV-2601-00001");
  assert.equal(paper.element("p-ARXIV-2601-00001").scrolled, false, "the view itself is not scrolled to");
});

test("an unknown or malformed address shows the first view", () => {
  for (const hash of ["#no-such-thing", "#%E0"]) {
    const page = loadPage(hash);
    assert.equal(page.element("activity").hidden, false, hash);
  }
});

test("changing the address switches views", () => {
  const page = loadPage("");
  page.context.location.hash = "#pins";
  page.listeners.hashchange();
  assert.equal(page.element("pins").hidden, false);
  assert.equal(page.element("activity").hidden, true);
});

test("without data the page says how to get it", () => {
  const page = loadPage("", { data: null });
  assert.match(page.element("recap-views").innerHTML, /No data found/);
});

test("the graph tab says so when the drawing library did not load", () => {
  const page = loadPage("#graph");
  assert.match(page.element("details").innerHTML, /drawing library didn/);
});

test("the graph tab reports a broken or empty graph instead of drawing", () => {
  const broken = loadPage("#graph", {
    data: { ...DATA, graph: { entities: [], relations: [], error: "bad <graph>" } },
    withCytoscape: true,
  });
  assert.match(broken.element("details").innerHTML, /can't be shown: bad &lt;graph&gt;/);
  const empty = loadPage("#graph", {
    data: { ...DATA, graph: { entities: [], relations: [], error: "" } },
    withCytoscape: true,
  });
  assert.match(empty.element("details").innerHTML, /No graph yet/);
});

// The graph is drawn by the real Cytoscape library, run without a screen, so styles and classes are the real ones.
const cytoscapeLib = require("./cytoscape-3.30.4.min.js");
const GRAPH = {
  entities: [
    { id: "paper:a", type: "paper", name: "Paper A", aliases: [] },
    { id: "concept:b", type: "concept", name: "Concept B", aliases: [] },
    { id: "method:c", type: "method", name: "Method C", aliases: [] },
    { id: "tool:d", type: "tool", name: "Tool D", aliases: [] },
  ],
  relations: [
    { from: "paper:a", rel: "proposes", to: "concept:b", source: "S", status: "verified" },
    { from: "paper:a", rel: "uses", to: "method:c", source: "S", status: "verified" },
  ],
  error: "",
};

// The page runs in its own realm, whose arrays and objects Cytoscape doesn't recognise: rebuild them in this one.
const inThisRealm = (value) => {
  if (Array.isArray(value)) return value.map(inThisRealm);
  if (value === null || typeof value !== "object") return value;
  return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, inThisRealm(item)]));
};

function drawPage(t, graph = GRAPH) {
  const drawn = [];
  const cytoscape = (config) => {
    const { elements, style, minZoom, maxZoom } = inThisRealm(config);
    const cy = cytoscapeLib({ elements, style, minZoom, maxZoom, headless: true, styleEnabled: true });
    drawn.push(cy);
    return cy;
  };
  t.after(() => drawn.forEach((cy) => cy.destroy()));
  const page = loadPage("#graph", { data: { ...DATA, graph }, cytoscape });
  return { page, cy: drawn[0] };
}

const drawGraph = (t, graph = GRAPH) => drawPage(t, graph).cy;

const ids = (nodes) => nodes.map((node) => node.id()).sort();
const alwaysLabelled = (cy) => ids(cy.nodes().filter((node) => node.style("min-zoomed-font-size") === "0px"));

test("graph labels are drawn at 13px, and shown only where they would be at least 8px on screen", (t) => {
  const cy = drawGraph(t);
  assert.equal(cy.nodes().length, 4);
  for (const node of cy.nodes()) {
    assert.equal(node.style("font-size"), "13px", node.id());
    assert.equal(node.style("min-zoomed-font-size"), "8px", node.id());
  }
});

test("the selected entity and its neighbours keep their labels at any zoom, and no other does", (t) => {
  const cy = drawGraph(t);
  assert.deepEqual(alwaysLabelled(cy), [], "nothing is selected yet");
  cy.getElementById("paper:a").emit("tap");
  assert.deepEqual(ids(cy.nodes(".selected")), ["paper:a"]);
  assert.deepEqual(ids(cy.nodes(".near")), ["concept:b", "method:c"]);
  assert.deepEqual(alwaysLabelled(cy), ["concept:b", "method:c", "paper:a"]);
});

test("selecting another entity moves the labels with it, and an entity with no links has no neighbours", (t) => {
  const cy = drawGraph(t);
  cy.getElementById("paper:a").emit("tap");
  cy.getElementById("tool:d").emit("tap");
  assert.deepEqual([ids(cy.nodes(".selected")), ids(cy.nodes(".near"))], [["tool:d"], []]);
  assert.deepEqual(alwaysLabelled(cy), ["tool:d"]);
  cy.getElementById("concept:b").emit("tap");
  assert.deepEqual([ids(cy.nodes(".selected")), ids(cy.nodes(".near"))], [["concept:b"], ["paper:a"]]);
  assert.deepEqual(alwaysLabelled(cy), ["concept:b", "paper:a"]);
});

test("a graph with hostile names is drawn, and each label is the name as text", (t) => {
  const names = ["<img src=x onerror=alert(1)>", "__proto__", "x".repeat(5000), "‮evil​", 'A "quote" & <b>'];
  const entities = names.map((name, n) => ({ id: `concept:n${n}`, type: "concept", name, aliases: [] }));
  entities.push({ id: "paper:p", type: "paper", name: "P", aliases: ["<b>alias</b>"] }); // a paper shows its alias
  entities.push({ id: "tool:x", type: "tool", name: "No aliases key" }); // a record with no aliases at all
  const cy = drawGraph(t, { entities, relations: [], error: "" });
  assert.equal(cy.nodes().length, names.length + 2);
  names.forEach((name, n) => assert.equal(cy.getElementById(`concept:n${n}`).data("label"), name));
  assert.equal(cy.getElementById("paper:p").data("label"), "<b>alias</b>");
  cy.getElementById("concept:n0").emit("tap");
  assert.deepEqual(alwaysLabelled(cy), ["concept:n0"]);
});

test("before anything is selected the side panel lists the types with their counts, each opening to its names", (t) => {
  const { page } = drawPage(t);
  const panel = page.element("details");
  assert.deepEqual(
    panel.children.map((child) => [child.tag, child.textContent]),
    [
      ["h2", "Select an entity"],
      ["p", panel.children[1].textContent],
      ["h3", "Entities by type"],
      ["details", ""],
      ["details", ""],
      ["details", ""],
      ["details", ""],
    ],
  );
  const groups = panel.children.filter((child) => child.tag === "details");
  assert.deepEqual(
    groups.map((group) => group.children[0].textContent),
    ["concept (1)", "method (1)", "paper (1)", "tool (1)"],
  );
  assert.deepEqual(
    groups[0].children.map((child) => [child.tag, child.textContent]),
    [
      ["summary", "concept (1)"],
      ["button", "Concept B"],
    ],
  );
});

test("a name in the side panel selects its entity, and a long type is cut after 50 names", (t) => {
  const entities = Array.from({ length: 53 }, (_, n) => ({
    id: `author:a${String(n).padStart(2, "0")}`,
    type: "author",
    name: `Author ${String(n).padStart(2, "0")}`,
    aliases: [],
  }));
  const { page, cy } = drawPage(t, { entities, relations: [], error: "" });
  const group = page.element("details").children.find((child) => child.tag === "details");
  assert.equal(group.children[0].textContent, "author (53)");
  assert.equal(group.children.length, 1 + 50 + 1);
  assert.equal(group.children[1].textContent, "Author 00");
  assert.equal(group.children[50].textContent, "Author 49");
  assert.equal(group.children[51].textContent, "... and 3 more: search for the rest");
  group.children[2].handlers.click();
  assert.deepEqual(ids(cy.nodes(".selected")), ["author:a01"]);
  assert.equal(page.element("details").children[1].textContent, "Author 01");
});

test("a type of exactly 50 names is not cut", (t) => {
  const entities = Array.from({ length: 50 }, (_, n) => ({
    id: `tool:t${n}`,
    type: "tool",
    name: `T${n}`,
    aliases: [],
  }));
  const { page } = drawPage(t, { entities, relations: [], error: "" });
  const group = page.element("details").children.find((child) => child.tag === "details");
  assert.equal(group.children.length, 1 + 50);
});

const groupsOf = (page) => page.element("details").children.filter((child) => child.tag === "details");
const groupNames = (page) => groupsOf(page).map((group) => group.children[0].textContent);

test("a selected entity has a way back to the list of types, and so does a tap on the background", (t) => {
  const { page, cy } = drawPage(t);
  groupsOf(page)[0].children[1].handlers.click();
  assert.deepEqual(ids(cy.nodes(".selected")), ["concept:b"]);
  const [back, heading] = page.element("details").children;
  assert.deepEqual([back.tag, back.textContent, heading.textContent], ["button", "← All entities", "Concept B"]);
  back.handlers.click();
  assert.deepEqual(ids(cy.nodes(".selected")), []);
  assert.deepEqual(groupNames(page), ["concept (1)", "method (1)", "paper (1)", "tool (1)"]);
  groupsOf(page)[1].children[1].handlers.click();
  assert.deepEqual(ids(cy.nodes(".selected")), ["method:c"]);
  cy.getElementById("method:c").emit("tap");
  assert.deepEqual(ids(cy.nodes(".selected")), ["method:c"], "a tap on a node does not go back");
  cy.emit("tap");
  assert.deepEqual(ids(cy.nodes(".selected")), []);
  assert.equal(page.element("details").children[0].textContent, "Select an entity");
});

test("the type the user had open is still open after going back, and closing it forgets it", (t) => {
  const { page } = drawPage(t);
  assert.deepEqual(
    groupsOf(page).map((group) => group.open),
    [false, false, false, false],
  );
  const method = () => groupsOf(page)[1];
  method().open = true;
  method().handlers.toggle();
  method().children[1].handlers.click();
  page.element("details").children[0].handlers.click();
  assert.deepEqual(
    groupsOf(page).map((group) => group.open),
    [false, true, false, false],
  );
  groupsOf(page)[0].open = true; // another type opens: the last one opened is the one kept
  groupsOf(page)[0].handlers.toggle();
  groupsOf(page)[1].open = false; // closing a type that is not the kept one changes nothing
  groupsOf(page)[1].handlers.toggle();
  groupsOf(page)[0].children[1].handlers.click();
  page.element("details").children[0].handlers.click();
  assert.deepEqual(
    groupsOf(page).map((group) => group.open),
    [true, false, false, false],
  );
  groupsOf(page)[0].open = false;
  groupsOf(page)[0].handlers.toggle();
  groupsOf(page)[0].children[1].handlers.click();
  page.element("details").children[0].handlers.click();
  assert.deepEqual(
    groupsOf(page).map((group) => group.open),
    [false, false, false, false],
  );
});

test("a type hidden by the filter bar is left out of the list, and comes back when it is shown again", (t) => {
  const { page } = drawPage(t);
  const checkbox = (n) => page.element("filters").children[n].children[0];
  const concept = checkbox(0);
  concept.checked = false;
  concept.handlers.change();
  assert.deepEqual(groupNames(page), ["method (1)", "paper (1)", "tool (1)"]);
  concept.checked = true;
  concept.handlers.change();
  assert.deepEqual(groupNames(page), ["concept (1)", "method (1)", "paper (1)", "tool (1)"]);
  groupsOf(page)[0].children[1].handlers.click(); // while an entity is selected, the panel stays on it
  const heading = page.element("details").children[1].textContent;
  checkbox(3).checked = false;
  checkbox(3).handlers.change();
  assert.equal(page.element("details").children[1].textContent, heading);
});
