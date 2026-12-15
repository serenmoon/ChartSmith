const root = document.querySelector("#root");
const TONES = new Set(["blue", "green", "purple", "amber", "rose", "neutral"]);

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null && text !== "") node.textContent = String(text);
  return node;
}

function toneClass(tone) {
  return `cs-tone-${TONES.has(tone) ? tone : "blue"}`;
}

function renderSteps(data) {
  const list = el("ol", "cs-stack");
  const steps = Array.isArray(data.steps) ? data.steps : [];
  steps.forEach((step, index) => {
    const item = el("li", "cs-stage");
    const card = el("div", `cs-step ${toneClass(step.tone)}`);
    card.append(el("div", "cs-step-title", step.title || ""));
    if (step.desc) card.append(el("div", "cs-step-desc", step.desc));
    item.append(card);
    if (index < steps.length - 1) {
      const link = el("div", "cs-link");
      link.setAttribute("aria-hidden", step.link ? "false" : "true");
      if (step.link) link.append(el("span", "cs-link-label", step.link));
      item.append(link);
    }
    list.append(item);
  });
  return list;
}

function renderCards(data) {
  const grid = el("ul", "cs-grid");
  const steps = Array.isArray(data.steps) ? data.steps : [];
  steps.forEach((step) => {
    const item = el("li", "cs-grid-item");
    const card = el("div", `cs-tile ${toneClass(step.tone)}`);
    card.append(el("div", "cs-tile-title", step.title || ""));
    if (step.desc) card.append(el("div", "cs-tile-desc", step.desc));
    item.append(card);
    grid.append(item);
  });
  return grid;
}

function renderTable(rawTable) {
  if (!rawTable || !Array.isArray(rawTable.headers) || !rawTable.headers.length) return null;
  const wrap = el("div", "cs-table-wrap");
  const table = el("table", "cs-table");
  const thead = el("thead");
  const headRow = el("tr");
  rawTable.headers.forEach((header) => headRow.append(el("th", "", header)));
  thead.append(headRow);
  const tbody = el("tbody");
  (Array.isArray(rawTable.rows) ? rawTable.rows : []).forEach((row) => {
    const tr = el("tr");
    rawTable.headers.forEach((_, index) => {
      tr.append(el("td", "", Array.isArray(row) ? row[index] ?? "" : ""));
    });
    tbody.append(tr);
  });
  table.append(thead, tbody);
  wrap.append(table);
  return wrap;
}

function render(data) {
  if (!data || typeof data !== "object") return;
  if (!root) return;
  const card = el("article", "cs-card");
  const header = el("header", "cs-header");
  header.append(el("h2", "cs-title", data.title || "步骤卡片"));
  if (data.subtitle) header.append(el("p", "cs-subtitle", data.subtitle));
  card.append(header);

  if (data.mode === "cards") {
    card.append(renderCards(data));
  } else {
    card.append(renderSteps(data));
  }

  const table = renderTable(data.table);
  if (table) card.append(table);
  if (data.note) card.append(el("div", "cs-note", data.note));
  root.replaceChildren(card);
}

const bridge = window.AstrBotPluginView;
if (!bridge) {
  if (window.__CHARTSMITH_PREVIEW__) render(window.__CHARTSMITH_PREVIEW__);
  else if (root) root.textContent = "卡片暂时无法显示";
} else {
  try {
    await bridge.ready();
    bridge.view.subscribe(({ data }) => render(data));
    bridge.onContext(({ locale }) => {
      if (locale) document.documentElement.lang = locale;
    });
  } catch (error) {
    if (root) root.textContent = "卡片加载失败，请查看文字版。";
  }
}
