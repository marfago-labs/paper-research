// Pure functions for the recap page, with no DOM access, so they can be tested with
// `node --test skills/recap/page/recap-lib.test.js`. The page loads this file with a script tag.
// All text from the data is escaped before it is formatted.
(function (lib) {
  "use strict";

  const STATUS_ORDER = ["read", "skim", "partial", "unread-link", "archive", "done", "dropped"];
  const GRAPH_GAPS = new Map([
    ["missing", "not in graph"],
    ["unextracted", "nothing extracted yet"],
  ]);
  const PAPER_ID = /ARXIV:\d{4}\.\d{4,5}|DOI:10\.\d{4,9}\/[^\s`,;)<&]*[^\s`,;)<&.]/g;
  const ENTITIES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  const INSIGHT_FIELDS = [
    ["insight", "Insight"],
    ["why", "Why"],
    ["sources", "Sources"],
    ["evidence", "Evidence"],
    ["users_view", "User's view"],
    ["tags", "Tags"],
    ["added", "Added"],
  ];

  function esc(text) {
    return String(text ?? "").replace(/[&<>"']/g, (c) => ENTITIES[c]);
  }

  function anchor(paperId) {
    return (
      "p-" +
      String(paperId)
        .replace(/[^A-Za-z0-9]+/g, "-")
        .replace(/^-+|-+$/g, "")
    );
  }

  // Escape, then render `code` and **bold**, and link paper IDs that are on the list.
  function inline(text, known) {
    let out = esc(text)
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    if (known) out = out.replace(PAPER_ID, (id) => (known.has(id) ? `<a href="#${anchor(id)}">${id}</a>` : id));
    return out;
  }

  function safeUrl(url) {
    return /^https?:\/\//.test(url || "") ? esc(url) : "";
  }

  // The class of a link's evidence line in the Graph tab: anything short of verified, such as a reported or
  // inferred link, is marked, since it wasn't checked in the study that made the claim.
  function evidenceClass(status) {
    return status === "verified" ? "evidence" : "evidence weaker";
  }

  function gapLabel(status) {
    return GRAPH_GAPS.get(status) || "";
  }

  // Whether a paper belongs under "Needs graph extraction": one missing from the graph, or one read in full (done) or
  // in part (partial) with nothing extracted. A paper still to read or skim is extracted when it is read, so it isn't
  // listed.
  function needsExtraction(paper) {
    return (
      paper.graph === "missing" ||
      (paper.graph === "unextracted" && (paper.status === "done" || paper.status === "partial"))
    );
  }

  // Whether a paper's status says it is still to read or skim, though things were already extracted from it: it was
  // read at least in part, so its status is out of date.
  function staleStatus(paper) {
    return (paper.status === "read" || paper.status === "skim") && paper.graph === "extracted";
  }

  function staleLabel(paper) {
    return `extracted, but still to ${paper.status}`;
  }

  // The part of the address after #, decoded. A malformed address gives "" instead of an error.
  function hashName(hash) {
    try {
      return decodeURIComponent(String(hash || "").slice(1));
    } catch {
      return "";
    }
  }

  function groupBy(items, key) {
    const groups = new Map();
    items.forEach((item) => {
      const value = key(item);
      if (!groups.has(value)) groups.set(value, []);
      groups.get(value).push(item);
    });
    return groups;
  }

  function renderActivity(data, known) {
    const items = [
      ...data.papers.map((p) => [
        p.added,
        "paper",
        `Added <a href="#${anchor(p.id)}">${esc(p.title)}</a> as <em>${esc(p.status)}</em>`,
      ]),
      ...data.pins.map((p) => [p.added, "pin", `Pinned ${esc(p.type)}: ${inline(p.title)}`]),
      ...data.insights.map((i) => [
        i.added,
        "insight",
        `Logged insight: <a href="#${esc(i.id)}">${inline(i.title)}</a>`,
      ]),
      ...data.facts.map((f) => [f.added, esc(f.type), inline(f.text, known)]),
    ];
    if (!items.length) return '<p class="empty">Nothing recorded yet.</p>';
    const days = groupBy(items, (item) => item[0] || "");
    const order = [...days.keys()].sort().reverse();
    return order
      .map((day, index) => {
        const rows = days.get(day);
        const kinds = [...groupBy(rows, (row) => row[1])]
          .sort()
          .map(([kind, list]) => `${list.length} ${kind}${list.length > 1 ? "s" : ""}`);
        const list = rows.map(([, kind, text]) => `<li><span class="tag">${kind}</span> ${text}</li>`).join("");
        return `<details${index === 0 ? " open" : ""}><summary><strong>${esc(day || "No date")}</strong> · ${kinds.join(", ")}</summary><ul>${list}</ul></details>`;
      })
      .join("");
  }

  function paperTitle(p) {
    const url = safeUrl(p.url);
    return url ? `<a href="${url}" target="_blank" rel="noopener noreferrer">${esc(p.title)}</a>` : esc(p.title);
  }

  function paperGap(p) {
    const label = needsExtraction(p) ? gapLabel(p.graph) : staleStatus(p) ? staleLabel(p) : "";
    return label ? ` <span class="tag warn">${label}</span>` : "";
  }

  // A list of papers with a warning each, under the Activity tab's counts; nothing when the list is empty.
  function gapList(title, papers, label, note) {
    if (!papers.length) return "";
    const items = papers
      .map((p) => `<li><a href="#${anchor(p.id)}">${esc(p.title)}</a> <span class="tag warn">${label(p)}</span></li>`)
      .join("");
    return `<div class="gaps"><h3>${title} (${papers.length})</h3><ul>${items}</ul><p class="meta">${note}</p></div>`;
  }

  function linkedInsights(insights) {
    const items = insights
      .map((i) => `<li><span class="tag">insight</span> <a href="#${esc(i.id)}">${inline(i.title)}</a></li>`)
      .join("");
    return items ? `<ul class="linked">${items}</ul>` : "";
  }

  // Whether the paper has citation counts. A paper Semantic Scholar doesn't know has only the date it was checked.
  function hasCounts(p) {
    return Boolean(p.standing) && typeof p.standing.citations === "number";
  }

  // Years since publication, at least 1, counted from the year the data was generated.
  function age(p, year) {
    const published = p.standing && p.standing.year;
    return published && year ? Math.max(1, year - published) : 1;
  }

  function plural(n, word) {
    return `${n} ${word}${n === 1 ? "" : "s"}`;
  }

  // Citation counts from Semantic Scholar, with the date they were checked, since they change.
  function standingLine(p, year) {
    const s = p.standing;
    if (!s) return "citations not checked yet";
    if (!hasCounts(p)) return `no citation data · checked ${esc(s.checked)}`;
    const influential = s.influential ? ` (${s.influential} influential)` : "";
    const parts = [plural(s.citations, "citation") + influential, s.venue, s.year, `checked ${s.checked}`];
    return parts.filter(Boolean).map(esc).join(" · ") + earlyTag(s, year);
  }

  // Citations mean little in a paper's first months, so a paper from this year is marked as too early to judge.
  function earlyTag(s, year) {
    return s.year && year && year - s.year < 1 ? ' <span class="tag">new: too early to judge</span>' : "";
  }

  // How often the paper comes up in the user's own collection: cited by their papers, and in their notes.
  function collectionLine(p) {
    const c = p.collection || {};
    const parts = [
      c.cited_by ? `cited by ${c.cited_by} of your papers` : "",
      c.insights ? plural(c.insights, "insight") : "",
      c.pins ? plural(c.pins, "pin") : "",
    ].filter(Boolean);
    return parts.length ? ` · in your collection: ${parts.join(", ")}` : "";
  }

  function renderPaper(p, insights, year) {
    const label = p.id.startsWith("http") ? "link" : p.id;
    return (
      `<article id="${anchor(p.id)}"><h3>${paperTitle(p)}</h3>` +
      `<p class="meta">${esc(label)} · added ${esc(p.added)} · rating ${esc(p.rating || "-")} · ${esc(p.tags)}</p>` +
      `<p class="meta">${standingLine(p, year)}${collectionLine(p)}</p>` +
      `<p>${inline(p.summary)}${paperGap(p)}</p>${linkedInsights(insights)}</article>`
    );
  }

  // Ways to sort the papers. Papers without the number sort last.
  const PAPER_ORDERS = new Map([
    ["status", ["by reading status", null]],
    ["cited", ["most cited", (p) => (hasCounts(p) ? p.standing.citations : -1)]],
    // Without a year there is nothing to divide by, so the paper sorts with those that have no counts.
    [
      "per-year",
      [
        "most cited per year",
        (p, year) => (hasCounts(p) && p.standing.year ? p.standing.citations / age(p, year) : -1),
      ],
    ],
    [
      "collection",
      [
        "most connected in your collection",
        (p) => {
          const c = p.collection || {};
          return (c.cited_by || 0) + (c.insights || 0) + (c.pins || 0);
        },
      ],
    ],
  ]);

  function insightIndex(data) {
    const byPaper = new Map();
    data.insights.forEach((i) =>
      i.papers.forEach((id) => {
        if (!byPaper.has(id)) byPaper.set(id, []);
        byPaper.get(id).push(i);
      }),
    );
    return byPaper;
  }

  // The list of paper cards in one of the PAPER_ORDERS. An unknown order falls back to reading status.
  function renderPaperList(data, order) {
    if (!data.papers.length) return '<p class="empty">No papers yet.</p>';
    const year = parseInt(String(data.generated || ""), 10) || 0;
    const insightsByPaper = insightIndex(data);
    const card = (p) => renderPaper(p, insightsByPaper.get(p.id) || [], year);
    const score = PAPER_ORDERS.has(order) && PAPER_ORDERS.get(order)[1];
    if (!score) return renderByStatus(data, card);
    const newest = (a, b) => (b.added || "").localeCompare(a.added || "");
    return [...data.papers]
      .sort((a, b) => score(b, year) - score(a, year) || newest(a, b))
      .map(card)
      .join("");
  }

  function renderPapers(data) {
    const options = [...PAPER_ORDERS].map(([value, [label]]) => `<option value="${value}">${label}</option>`).join("");
    const control = data.papers.length
      ? `<label class="order">Sort <select id="paper-order" aria-label="Sort papers">${options}</select></label>`
      : "";
    return `${control}<div id="paper-list">${renderPaperList(data, "status")}</div>`;
  }

  function renderByStatus(data, card) {
    const groups = groupBy(data.papers, (p) => p.status || "");
    const order = [...STATUS_ORDER, ...[...groups.keys()].filter((s) => !STATUS_ORDER.includes(s)).sort()];
    return order
      .filter((status) => groups.has(status))
      .map((status) => {
        const papers = [...groups.get(status)].sort((a, b) => (b.added || "").localeCompare(a.added || ""));
        const cards = papers.map(card).join("");
        return `<h3 class="group">${esc(status || "no status")} (${papers.length})</h3>${cards}`;
      })
      .join("");
  }

  function renderInsights(data, known) {
    if (!data.insights.length) return '<p class="empty">No insights yet.</p>';
    return data.insights
      .map((i) => {
        const rows = INSIGHT_FIELDS.filter(([key]) => i[key])
          .map(([key, label]) => `<dt>${label}</dt><dd>${inline(i[key], known)}</dd>`)
          .join("");
        const kind = i.kind ? ` <span class="tag">${esc(i.kind)}</span>` : "";
        return `<article id="${esc(i.id)}"><h3>${inline(i.title)}${kind}</h3><dl>${rows}</dl></article>`;
      })
      .join("");
  }

  function renderPins(data, known) {
    if (!data.pins.length) return '<p class="empty">No pins yet.</p>';
    const groups = groupBy(data.pins, (p) => p.type);
    return [...groups.keys()]
      .sort()
      .map((type) => {
        const list = groups
          .get(type)
          .map((p) => `<li><strong>${inline(p.title)}</strong>: ${inline(p.body, known)}</li>`)
          .join("");
        return `<details><summary><strong>${esc(type)}</strong> (${groups.get(type).length})</summary><ul>${list}</ul></details>`;
      })
      .join("");
  }

  // The graph's entity types, the largest first, each with its entities, the most linked to papers first and then by
  // name: what the graph tab's side panel lists before anything is selected.
  function typeGroups(graph) {
    const papers = new Set(graph.entities.filter((e) => e.type === "paper").map((e) => e.id));
    const linked = new Map();
    for (const { from, to } of graph.relations) {
      for (const [one, other] of [
        [from, to],
        [to, from],
      ]) {
        if (!papers.has(other)) continue;
        if (!linked.has(one)) linked.set(one, new Set());
        linked.get(one).add(other);
      }
    }
    const papersOf = (id) => (linked.has(id) ? linked.get(id).size : 0);
    const groups = groupBy(graph.entities, (e) => e.type);
    return [...groups.keys()]
      .sort((a, b) => groups.get(b).length - groups.get(a).length || a.localeCompare(b))
      .map((type) => ({
        type,
        count: groups.get(type).length,
        entities: groups
          .get(type)
          .map((e) => ({ id: e.id, name: e.name, papers: papersOf(e.id) }))
          .sort((a, b) => b.papers - a.papers || a.name.localeCompare(b.name)),
      }));
  }

  // Days between the last fact in user-facts.md and the newest paper, pin or insight before the page says so.
  const QUIET_DAYS = 2;

  // The HTML for the four recap views, and the counts shown in the tabs.
  function buildRecap(data) {
    const known = new Set(data.papers.map((p) => p.id));
    const stats = [
      [data.papers.length, "papers", "papers"],
      [data.papers.filter((p) => p.status === "read").length, "to read", "papers"],
      [data.papers.filter((p) => p.status === "skim").length, "to skim", "papers"],
      [data.papers.filter((p) => p.status === "partial").length, "read in part", "papers"],
      [data.insights.length, "insights", "insights"],
      [data.pins.length, "pins", "pins"],
      [data.facts.length, "facts", "activity"],
      [data.graph.entities.length, "graph entities", "graph"],
    ]
      .map(([n, label, tab]) => `<a class="stat" href="#${tab}"><b>${n}</b><span>${label}</span></a>`)
      .join("");
    const graphNote = data.graph.error
      ? `<p class="warning">The graph can't be shown: ${esc(data.graph.error)}</p>`
      : "";
    const quiet =
      data.lastFact && data.lastFact.days >= QUIET_DAYS
        ? `<p class="warning">Papers, pins or insights were added up to ${esc(data.lastFact.activity)}, but the last fact in user-facts.md is from ${esc(data.lastFact.date)}, ${data.lastFact.days} days earlier. Ask Claude to log what you have said or done since.</p>`
        : "";
    const gaps =
      gapList(
        "Needs graph extraction",
        data.papers.filter(needsExtraction),
        (p) => gapLabel(p.graph),
        "Ask Claude to extract these into the graph, or discuss them with /read.",
      ) +
      gapList(
        "Status out of date",
        data.papers.filter(staleStatus),
        staleLabel,
        "Ask Claude to set each to done, or to partial if it was read only in part.",
      );
    const view = (id, title, body) =>
      `<div class="recap view" data-view="${id}" id="${id}" hidden><h2>${title}</h2>${body}</div>`;
    return {
      html:
        view(
          "activity",
          "Activity",
          `<div class="stats">${stats}</div>${graphNote}${quiet}${gaps}<section>${renderActivity(data, known)}</section>`,
        ) +
        view("papers", "Papers", renderPapers(data)) +
        view("insights", "Insights", renderInsights(data, known)) +
        view("pins", "Pins", renderPins(data, known)),
      counts: {
        papers: data.papers.length,
        insights: data.insights.length,
        pins: data.pins.length,
        graph: data.graph.entities.length,
      },
    };
  }

  Object.assign(lib, {
    esc,
    anchor,
    inline,
    safeUrl,
    evidenceClass,
    gapLabel,
    needsExtraction,
    staleStatus,
    hashName,
    groupBy,
    typeGroups,
    buildRecap,
    renderPaperList,
  });
})(typeof module === "object" && module.exports ? module.exports : (window.RecapLib = {}));
