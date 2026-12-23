(function attachTimeMap(root, factory) {
  const commonJs = typeof module === "object" && module.exports;
  // 泳道、期間與日序都來自 timelords-model.js；頁面在本檔之前載入它，在本檔之後載入 timelords.js。
  const api = factory(commonJs ? require("./timelords-model.js") : root.ArmillaryTimelordsModel);
  if (commonJs) module.exports = api;
  if (root) root.ArmillaryTimeMap = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildTimeMap(Model) {
  "use strict";

  // 時間主星一章的時間軸：各技法的泳道疊在同一條線性的時間軸上，一條直線標出選定的一天；下方列出那一天每種技法輪到誰，
  // 再下面是可以逐層展開的期間樹。只讀畫面模型：選定的一天只留在本頁，不寫網址、不存、也不因此送出任何請求。
  // 期間的日期一律是回應原值；日序只用來排位置，與寫出使用者自己選的那一天。

  const DAY_MS = 86400000;
  const DAYS_PER_DECADE_VIEW = 3653;
  const SCROLL_SETTLE_MS = 250;
  const YEARS_PER_CYCLE = 12;
  const MONTHLY = "monthly_profection";
  const PROFECTION = "annual_profection";
  const ZOOMS = Object.freeze([["life", "一生"], ["decade", "前後十年"], ["year", "一年"]]);
  const JUMPS = Object.freeze([["year", "年（年界）"], ["1", "第一層（主期、大期）"], ["2", "第二層（子期、小期）"]]);
  const DEPTHS = Object.freeze([["1", "只畫第一層"], ["2", "畫到第二層"]]);
  const SAMPLE_NAMES = Object.freeze({ interval_start: "開頭", representative_anchor: "中間", interval_end: "結尾" });
  // 播放：[每拍毫秒, 每拍天數]。一生每秒約一年、前後十年每秒約一個月、一年每秒三天，都是固定速度。
  const PLAY_PACE = Object.freeze({ life: [200, 73], decade: [200, 6], year: [333, 1] });
  const PLAY_NOTE = "播放時，一生每秒約走一年，前後十年每秒約一個月，一年每秒約三天；走到圖的右端，或你做任何操作，就會停下。";
  const STILL_NOTE = "你的裝置設定了減少動態效果，這裡不自動播放；請用上一段、下一段逐段看。";

  const isoOf = (day) => new Date(day * DAY_MS).toISOString().slice(0, 10);
  const holds = (item, day) => item.startDay <= day && day < item.endDay;

  /** 圖上的技法：[{ id, title, technique, branches: [{ role, lanes: [第一層, 第二層?] }] }]；三個時刻不同時每個時刻一支。 */
  function systemsOf(model) {
    const systems = new Map();
    model.lanes.filter((lane) => lane.technique !== MONTHLY).forEach((lane) => {
      if (!systems.has(lane.group)) {
        systems.set(lane.group, { id: lane.group, title: Model.systemTitle(lane.group) || lane.title, technique: lane.technique, branches: [] });
      }
      const { branches } = systems.get(lane.group);
      let branch = branches.find((candidate) => candidate.role === lane.sampleRole);
      if (!branch) { branch = { role: lane.sampleRole, lanes: [] }; branches.push(branch); }
      branch.lanes.push(lane);
    });
    systems.forEach((system) => {
      system.branches.sort((a, b) => Model.SAMPLE_ORDER.indexOf(a.role) - Model.SAMPLE_ORDER.indexOf(b.role));
      system.branches.forEach((branch) => branch.lanes.sort((a, b) => a.level - b.level));
    });
    return [...systems.values()];
  }

  function clampDay(model, day) { return Math.min(Math.max(day, model.domain.startDay), model.domain.endDay - 1); }

  /**
   * 第一層裡沒有第二層的那幾段：期間 id → "fetch"（按了可以取）或 "unlisted"（三個時刻不同時，回應只列所請求那一年
   * 所在的大期，不另外取）。畫面照實寫，不讓人以為那一段不再細分。
   */
  function gapsOf(model, systems) {
    const fetchable = new Set(Model.missingLevel2(model, model.domain.startDay, model.domain.endDay).map((entry) => entry.id));
    const gaps = new Map();
    systems.forEach((system) => system.branches.forEach(({ role, lanes: [first, second] }) => {
      if (!second || second.level !== 2) return;
      const divided = new Set(second.items.map((item) => item.parentId));
      first.items.forEach((item) => {
        if (fetchable.has(item.id)) gaps.set(item.id, "fetch");
        else if (role && !divided.has(item.id)) gaps.set(item.id, "unlisted");
      });
    }));
    return gaps;
  }

  /** 某一天每種技法、每個時刻各輪到哪一段；gap 是這一段缺第二層的原因（見 gapsOf），不缺時是 null。 */
  function readingsAt(model, systems, day) {
    const gaps = gapsOf(model, systems);
    return systems.flatMap((system) => system.branches.map((branch) => {
      const [first, second] = [1, 2].map((level) => {
        const lane = branch.lanes.find((candidate) => candidate.level === level);
        return lane ? Model.itemAt(model, lane.id, day) : null;
      });
      return { system, role: branch.role, first, second, gap: (first && gaps.get(first.id)) || null };
    }));
  }

  /** 選定的層裡全部的分界日（由小到大）。第二層含第一層的分界：還沒取第二層的那幾段，至少停在它的頭尾。 */
  function boundariesOf(model, systems, jump) {
    const days = new Set();
    if (jump === "year") { model.years.forEach((year) => days.add(year.startDay)); } else {
      systems.filter((system) => system.technique !== PROFECTION).forEach((system) => system.branches.forEach((branch) => {
        branch.lanes.filter((lane) => lane.level <= Number(jump)).forEach((lane) => lane.items.forEach((item) => {
          days.add(item.startDay);
          if (!item.end.open) days.add(item.endDay);
        }));
      }));
    }
    return [...days].filter((day) => day >= model.domain.startDay && day < model.domain.endDay).sort((a, b) => a - b);
  }

  function nextBoundary(boundaries, day, direction) {
    const found = direction > 0 ? boundaries.find((edge) => edge > day) : boundaries.filter((edge) => edge < day).at(-1);
    return found === undefined ? null : found;
  }

  const named = (item) => `${item.label}${item.aside ? `（年主星 ${item.aside.label}）` : ""}`;
  const endText = (item) => (item.end.open ? "超出本站能計算的範圍（到 2399 年為止）" : item.end.localDate);
  const secondName = (system) => ({ firdaria: "子期", zodiacal_releasing: "小期" }[system.technique] || "第二層");
  const firstName = (system) => ({ firdaria: "主期", zodiacal_releasing: "大期" }[system.technique] || (system.technique === PROFECTION ? "" : "第一層"));

  /** 這一天剛好換段的有哪些（報讀與日期旁的一句）。 */
  function changesAt(readings, day) {
    return readings.flatMap(({ system, role, first, second }) => [[first, firstName(system)], [second, secondName(system)]]
      .filter(([item]) => item && item.startDay === day && item.kind !== "node")
      .map(([item, level]) => `${system.title}${role ? `（${SAMPLE_NAMES[role]}）` : ""}${level ? `・${level}` : ""}換到${item.label}`));
  }

  /** 年度小限依 12 年一輪分組：[{ index, items }]。 */
  function cyclesOf(items) {
    const cycles = new Map();
    items.forEach((item) => {
      const index = Math.floor(item.record.detail.completed_years / YEARS_PER_CYCLE);
      if (!cycles.has(index)) cycles.set(index, { index, items: [] });
      cycles.get(index).items.push(item);
    });
    return [...cycles.values()];
  }

  /** 出生時刻不確定時圖上怎麼畫：不同的並列三條，相同的只畫一條、日期取自中間那個時刻。時刻確定時回 null。 */
  function uncertaintyNote(model, systems) {
    if (model.precision === "exact") return null;
    const anchored = new Set(model.data.lanes.filter((lane) => lane.basis === "representative_anchor_sample").map((lane) => lane.group));
    const titles = (keep) => systems.filter(keep).map((system) => system.title).join("、");
    const same = titles((system) => anchored.has(system.id));
    const differs = titles((system) => system.branches.length > 1);
    return [
      model.precision === "date_only" ? "出生時間只知道日期，那一天的開頭、中間、結尾各算一次。" : "出生時間只知道到小時，那一小時的開頭、中間、結尾各算一次。",
      differs && `${differs}三個時刻不同，並列三條，不替你挑一個。`,
      same && `${same}三個時刻相同，只畫一條，日期取自中間那個時刻；實際的出生時刻不同時，分界的日期可能跟著移動。`,
    ].filter(Boolean).join("");
  }

  function create(context) {
    const { doc, win, state, body, node, glyph, titledSection, segmented, codeNote, matches, onSelect, onZoom, onVisible, onFetch } = context;
    const fresh = () => ({ day: null, depth: "2", jump: "1", off: new Set(), opened: new Map(), group: null, stop: null, settings: false });
    let view = fresh();
    let refs = null;
    let playing = null;
    let scrollTimer = null;
    // 直線帶著畫面捲到的位置：這種捲動不去取第二層（選一天不送請求）；使用者自己捲動的才取。
    let ownLeft = null;
    const reduced = () => matches("(prefers-reduced-motion: reduce)");
    const cursor = () => (view.day === null ? Model.referenceDay(state.model, state.yearIndex) : clampDay(state.model, view.day));
    const shownSystems = () => refs.systems.filter((system) => !view.off.has(system.id));

    function button(id, text, onClick) {
      const element = node("button", "tl-map-btn", text);
      element.type = "button";
      element.id = id;
      element.addEventListener("click", () => { if (element.getAttribute("aria-disabled") !== "true") onClick(); });
      return element;
    }
    function choice(id, label, entries, value, onPick) {
      const wrap = node("span", "tl-map-choice");
      const name = node("label", "tl-dim", label);
      name.htmlFor = id;
      const select = doc.createElement("select");
      select.id = id;
      entries.forEach(([key, text]) => { const option = node("option", null, text); option.value = key; select.appendChild(option); });
      select.value = value;
      select.addEventListener("change", () => onPick(select.value));
      wrap.append(name, select);
      return wrap;
    }

    // ── 畫出 ──
    function sections() {
      const model = state.model;
      const systems = systemsOf(model);
      const [section, heading] = titledSection("tl-timeline", "annual-timeline-title", "一生的時間軸");
      refs = { section, systems };
      const head = node("div", "tl-panel-title");
      head.append(heading, node("span", "note", "紅線是你選的一天：拖滑桿、按上一段或下一段，或點足歲尺來移動。點任何一段看起訖、主星與算法；鍵盤左右鍵換一段，上下鍵換到上一排或下一排。"));
      section.append(head, toolbar(), dateLine(), frame(model));
      const uncertain = uncertaintyNote(model, systems);
      if (uncertain) section.appendChild(node("p", "note tl-map-uncertain", uncertain));
      section.append(legend(model), readout());
      section.appendChild(settings(systems));
      section.appendChild(node("p", "note", `斜線底紋只用來分辨相鄰兩段，不代表任何好壞。期間起訖只到「日」：原典只給年數，分秒是假精度。日期是${Model.DATE_NOTE}。${reduced() ? STILL_NOTE : PLAY_NOTE}`));
      refs.live = node("p", "visually-hidden");
      refs.live.setAttribute("aria-live", "polite");
      section.appendChild(refs.live);
      return [section, treeSection()];
    }
    function toolbar() {
      const bar = node("div", "tl-toolbar");
      const range = node("div", "tl-map-range");
      range.append(node("span", "tl-dim", "範圍"), segmented("時間軸範圍", ZOOMS, state.zoom, onZoom));
      const steps = node("div", "tl-map-steps");
      steps.setAttribute("role", "group");
      steps.setAttribute("aria-label", "移動選定的一天");
      refs.prev = button("annual-map-prev", "‹ 上一段", () => jump(-1));
      refs.today = button("annual-map-today", "今天", () => moveTo(state.model.todayDay));
      refs.next = button("annual-map-next", "下一段 ›", () => jump(1));
      steps.append(refs.prev, refs.today, refs.next);
      if (!reduced()) {
        refs.play = button("annual-map-play", playing ? "暫停" : "播放", () => (playing ? pause() : play()));
        steps.appendChild(refs.play);
      }
      bar.append(range, steps, choice("annual-map-jump", "一次跳一個", JUMPS, view.jump, (value) => { view.jump = value; update(); }));
      return bar;
    }
    function dateLine() {
      const line = node("p", "tl-map-date");
      refs.date = node("b", "tl-num");
      refs.age = node("span", "tl-map-age");
      refs.change = node("span", "tl-map-change");
      line.append(refs.date, refs.age, refs.change);
      return line;
    }
    function frame(model) {
      const box = node("div", "tl-frame");
      const sliderLabel = node("label", "tl-slider-label", "選一天");
      sliderLabel.htmlFor = "annual-map-slider";
      const slider = doc.createElement("input");
      Object.assign(slider, { type: "range", id: "annual-map-slider", className: "tl-slider" });
      slider.min = String(model.domain.startDay);
      slider.max = String(model.domain.endDay - 1);
      slider.step = "1";
      slider.addEventListener("input", () => { pause(); moveTo(Number(slider.value), false); });
      slider.addEventListener("change", announce);
      slider.addEventListener("keydown", onSliderKey);
      refs.slider = slider;
      const track = node("div", "tl-slider-track");
      track.appendChild(slider);
      const labels = node("div", "tl-labels");
      labels.setAttribute("aria-hidden", "true");
      const axisLabel = node("div", "tl-axis-label", "足歲");
      axisLabel.append(doc.createElement("br"), doc.createTextNode("西元"));
      labels.appendChild(axisLabel);
      const scroll = node("div", "tl-scroll");
      const canvas = node("div", "tl-canvas");
      // 刻度只是畫面上的尺：每一段的名稱已寫明起訖日期，報讀器不必再念一串「0 1990 1 1991」。
      const axis = node("div", "tl-axis");
      axis.setAttribute("aria-hidden", "true");
      axis.addEventListener("click", (event) => {
        const rect = axis.getBoundingClientRect();
        const { startDay, endDay } = state.model.domain;
        if (rect.width) moveTo(Math.floor(startDay + ((event.clientX - rect.left) / rect.width) * (endDay - startDay)));
      });
      canvas.append(axis, node("div", "tl-flags"));
      shownSystems().forEach((system) => system.branches.flatMap((branch) => branch.lanes)
        .filter((lane) => lane.level <= Number(view.depth)).forEach((lane, index) => {
          const className = `level-${Math.min(lane.level, 2)}${index ? "" : " first"}`;
          const label = node("div", `tl-lane-label ${className}`);
          const name = node("b");
          name.append(node("span", "tl-long", Model.laneMeta(lane.id.split("@")[0]).title), node("span", "tl-short", lane.short));
          label.append(name, node("small", null, lane.subtitle));
          labels.appendChild(label);
          const row = node("div", `tl-lane ${className}`);
          row.setAttribute("role", "group");
          row.setAttribute("aria-label", lane.title);
          row.dataset.lane = lane.id;
          if (lane.level === 2) laneGaps(system, lane).forEach((gap) => row.appendChild(gap));
          lane.items.forEach((item, order) => row.appendChild(segment(lane, item, order)));
          canvas.appendChild(row);
        }));
      scroll.appendChild(canvas);
      scroll.addEventListener("scroll", onScroll, { passive: true });
      canvas.addEventListener("keydown", onLaneKey);
      Object.assign(refs, { scroll, canvas, axis, flags: canvas.querySelector(".tl-flags") });
      box.append(sliderLabel, track, labels, scroll);
      return box;
    }
    /** 沒有第二層的那幾段：在第二層那一排留一格寫明，不留一片空白。 */
    function laneGaps(system, lane) {
      const missing = gapsOf(state.model, [system]);
      const [first] = system.branches.find((branch) => branch.lanes.includes(lane)).lanes;
      return first.items.filter((item) => missing.has(item.id)).map((item) => {
        const gap = node("div", "tl-gap");
        gap.setAttribute("aria-hidden", "true");
        gap.dataset.start = String(item.startDay);
        gap.dataset.end = String(item.endDay);
        gap.appendChild(node("span", null, missing.get(item.id) === "fetch" ? "還沒載入" : "沒有列出"));
        return gap;
      });
    }
    function segment(lane, item, index) {
      const element = node("button", `tl-seg-item${index % 2 ? " alt" : ""}${item.kind === "node" ? " node" : ""}${item.truncated ? " trunc" : ""}${item.kind === "loosing" ? " loose" : ""}`);
      element.type = "button";
      element.dataset.item = item.id;
      element.dataset.start = String(item.startDay);
      element.dataset.end = String(item.endDay);
      element.tabIndex = -1;
      element.setAttribute("aria-pressed", String(item.id === state.selected));
      element.setAttribute("aria-controls", "annual-detail");
      element.setAttribute("aria-label", `${lane.title}：${itemText(item)}`);
      const label = node("span", "tl-seg-label");
      const svg = glyph(item.glyph);
      if (svg) label.appendChild(svg);
      label.appendChild(node("span", "tl-seg-text", item.label));
      element.dataset.labelLength = String([...(item.label || "")].length);
      element.appendChild(label);
      if (item.kind === "loosing") element.appendChild(node("span", "tl-loose-mark"));
      if (holds(item, state.model.todayDay)) {
        element.classList.add("now");
        element.setAttribute("aria-current", "date");
      }
      element.addEventListener("click", () => onSelect(item.id, element));
      return element;
    }
    const marksOf = (item) => [item.kind === "loosing" ? "解鎖" : "", item.truncated ? "被上一層截斷" : ""].filter(Boolean);
    function itemText(item) {
      const marks = marksOf(item);
      return `${item.label}，${item.start.localDate} 到 ${endText(item)}${marks.length ? `，${marks.join("，")}` : ""}`;
    }
    function legend(model) {
      const has = (selector) => Boolean(refs.canvas.querySelector(selector));
      const box = node("div", "tl-legend");
      [
        ["tl-lg-cursor", "選定的一天", true], ["tl-lg-today", "今天", holds(model.domain, model.todayDay)],
        ["tl-lg-year", "年界（每年太陽回到出生位置的時刻）", state.zoom !== "life"],
        ["tl-lg-loose", "解鎖（輪完一圈跳到對宮）", has(".loose")], ["tl-lg-trunc", "被上一層截斷", has(".trunc")],
        ["tl-lg-node", "交點期不分子期", has(".tl-seg-item.node")], ["tl-lg-gap", "第二層還沒載入，或沒有列出", has(".tl-gap")],
      ].filter(([, , shown]) => shown).forEach(([className, text]) => {
        const entry = node("span");
        entry.append(node("i", className), doc.createTextNode(text));
        box.appendChild(entry);
      });
      return box;
    }
    function settings(systems) {
      const box = node("details", "tl-map-settings");
      box.open = view.settings;
      box.addEventListener("toggle", () => { view.settings = box.open; });
      box.appendChild(node("summary", null, "圖上畫哪些"));
      const row = node("div", "tl-map-pick");
      row.setAttribute("role", "group");
      row.setAttribute("aria-label", "圖上畫哪些技法");
      systems.forEach((system) => {
        const label = node("label", "tl-map-check");
        const check = doc.createElement("input");
        check.type = "checkbox";
        check.id = `annual-map-show-${system.id}`;
        check.checked = !view.off.has(system.id);
        check.addEventListener("change", () => {
          if (check.checked) view.off.delete(system.id); else view.off.add(system.id);
          redraw(check.id);
        });
        label.append(check, doc.createTextNode(system.title));
        row.appendChild(label);
      });
      box.append(row, choice("annual-map-depth", "層數", DEPTHS, view.depth, (value) => { view.depth = value; redraw("annual-map-depth"); }));
      return box;
    }
    /** 只重畫時間軸與期間樹（模型沒變）；焦點留在剛按的控制項。 */
    function redraw(focusId) {
      const left = refs.scroll.scrollLeft;
      refs.section.parentNode.replaceChildren(...sections());
      position(left);
      const again = doc.getElementById(focusId);
      if (again) again.focus({ preventScroll: true });
    }

    // ── 那一天輪到誰 ──
    function readout() {
      const table = node("table", "tl-now-table");
      refs.caption = node("caption");
      const row = node("tr");
      ["技法", "第一層", "第二層"].forEach((text) => { const th = node("th", null, text); th.scope = "col"; row.appendChild(th); });
      const thead = node("thead");
      thead.appendChild(row);
      refs.rows = node("tbody");
      table.append(refs.caption, thead, refs.rows);
      return table;
    }
    function periodCell(item) {
      const cell = node("td");
      if (!item) { cell.textContent = "這一天沒有期間"; return cell; }
      const name = node("span", "tl-now-name");
      const svg = glyph(item.glyph);
      if (svg) name.appendChild(svg);
      name.appendChild(doc.createTextNode(named(item)));
      cell.appendChild(name);
      if (item.kind !== "node") cell.appendChild(node("span", "tl-now-dates tl-num"));
      if (item.kind !== "node") cell.lastChild.append(node("span", null, `${item.start.localDate} →`), doc.createTextNode(" "), node("span", null, endText(item)));
      return cell;
    }
    function drawReadout(readings) {
      const rows = readings.map((reading) => {
        const { system, role, first, second, gap } = reading;
        const row = node("tr");
        row.dataset.system = system.id;
        if (role) row.dataset.role = role;
        const th = node("th", null, role ? `${system.title}（${SAMPLE_NAMES[role]}）` : system.title);
        th.scope = "row";
        let sub;
        if (system.technique === PROFECTION) { sub = node("td", "tl-dim", "月小限見逐年年表"); } else if (gap === "unlisted") {
          sub = node("td", "tl-dim", `${secondName(system)}沒有列出：三個時刻不同時，只列今年所在的那一段`);
        } else if (gap === "fetch") {
          sub = node("td", "tl-dim", `這一段的${secondName(system)}還沒載入 `);
          sub.appendChild(fetchButton(system, first));
        } else { sub = periodCell(second); }
        row.append(th, periodCell(first), sub);
        return row;
      });
      Model.unavailableTechniques(state.model).filter((entry) => entry.key !== MONTHLY).forEach((entry) => {
        const row = node("tr", "is-refused");
        const th = node("th", null, entry.title);
        th.scope = "row";
        const cell = node("td", null, `沒有算。${entry.text}`);
        cell.colSpan = 2;
        cell.appendChild(codeNote(entry.code));
        row.append(th, cell);
        rows.push(row);
      });
      refs.rows.replaceChildren(...rows);
    }
    function fetchButton(system, item) {
      const fetch = button(`annual-map-fetch-${system.id}`, "載入這一段", () => onFetch(item.id, item.startDay));
      fetch.setAttribute("aria-label", `載入這一段：${system.title} ${item.label}的${secondName(system)}`);
      fetch.disabled = state.stale;
      return fetch;
    }

    // ── 期間樹 ──
    function treeSection() {
      const [section, heading] = titledSection("tl-tree-box", "annual-tree-title", "期間樹");
      const hint = node("p", "note", "一層一層展開每種技法的期間；按一段的名稱，紅線就移到那一段的第一天。鍵盤：上下鍵移動，左右鍵收合與展開，Enter 選定。");
      hint.id = "annual-tree-hint";
      const tree = node("ul", "tl-tree");
      tree.setAttribute("role", "tree");
      tree.setAttribute("aria-labelledby", heading.id);
      tree.setAttribute("aria-describedby", hint.id);
      tree.addEventListener("click", onTreeClick);
      tree.addEventListener("keydown", onTreeKey);
      refs.tree = tree;
      refs.treeKey = null;
      section.append(heading, hint, tree);
      return section;
    }
    function isOpen(id, byDefault) { return view.opened.has(id) ? view.opened.get(id) : byDefault; }
    /**
     * 一個節點和它展開的子節點，攤平成一串 li：層級寫在 aria-level。巢狀的 li 會讓上層的名稱連同整棵子樹一起念。
     * 名稱就是看得見的字，另補一句只給報讀器的說明。
     */
    function treeNodes(list, level = 1) {
      return list.flatMap(({ id, name, dates, note, item, fetch, open, children }, index) => {
        const li = node("li");
        li.id = `annual-tree-${id}`;
        li.dataset.node = id;
        li.tabIndex = -1;
        Object.entries({ role: "treeitem", "aria-level": level, "aria-setsize": list.length, "aria-posinset": index + 1 })
          .forEach(([key, value]) => li.setAttribute(key, String(value)));
        const here = Boolean(item) && holds(item, cursor());
        const row = node("div", "tl-node");
        const label = node("span", "tl-node-name", name);
        row.append(node("span", "tl-twist"), label);
        if (dates) row.append(doc.createTextNode(" "), node("span", "tl-node-dates tl-num", dates));
        const spoken = [note, here ? "選定的一天在這一段" : ""].filter(Boolean).join("，");
        if (spoken) row.appendChild(node("span", "visually-hidden", `，${spoken}`));
        if (here) li.classList.add("at-cursor");
        if (item) {
          const svg = glyph(item.glyph);
          if (svg) label.prepend(svg);
          li.dataset.day = String(Math.max(item.startDay, state.model.domain.startDay));
          li.dataset.period = item.id;
          if (holds(item, state.model.todayDay)) li.setAttribute("aria-current", "date");
        }
        if (fetch) { li.dataset.fetch = fetch.id; li.dataset.fetchDay = String(fetch.startDay); }
        li.appendChild(row);
        if (!children) return [li];
        li.setAttribute("aria-expanded", String(open));
        return [li, ...(open ? treeNodes(children(), level + 1) : [])];
      });
    }
    const itemNode = (item, extra = {}) => ({ id: item.id, name: named(item), item, note: marksOf(item).join("，"),
      dates: `${item.start.localDate} → ${item.end.open ? "2399 年之後" : item.end.localDate}`, ...extra });
    function branchNodes(system, branch) {
      const [top, sub] = branch.lanes;
      const day = cursor();
      if (system.technique === PROFECTION) {
        return cyclesOf(top.items).map(({ index, items }) => {
          const id = `${top.id}#cycle-${index}`;
          return { id, name: `第 ${index + 1} 輪`, dates: `${index * YEARS_PER_CYCLE}–${index * YEARS_PER_CYCLE + items.length - 1} 足歲`,
            open: isOpen(id, items.some((item) => holds(item, day))), children: () => items.map((item) => itemNode(item)) };
        });
      }
      const missing = gapsOf(state.model, [system]);
      return top.items.map((item) => {
        const children = sub ? sub.items.filter((child) => child.parentId === item.id) : [];
        if (missing.get(item.id) === "unlisted") {
          return itemNode(item, { open: isOpen(item.id, holds(item, day)), children: () => [{ id: `${item.id}#unlisted`, name: `${secondName(system)}沒有列出` }] });
        }
        if (missing.has(item.id)) {
          return itemNode(item, { open: isOpen(item.id, holds(item, day)),
            children: () => [{ id: `${item.id}#fetch`, name: `${secondName(system)}還沒載入；按這裡載入這一段`, fetch: item }] });
        }
        const listed = children.filter((child) => child.kind !== "node");
        if (!listed.length) return itemNode(item, children.length ? { name: `${item.label}（不分子期）` } : {});
        return itemNode(item, { open: isOpen(item.id, holds(item, day)), children: () => listed.map((child) => itemNode(child)) });
      });
    }
    function drawTree(readings) {
      // 直線還在同一組期間裡就不重畫：播放與拖動時不必每一步都重建。
      const key = JSON.stringify(readings.map(({ first, second }) => [first && first.id, second && second.id]));
      if (key === refs.treeKey) return;
      refs.treeKey = key;
      const focused = refs.tree.contains(doc.activeElement);
      if (view.group === null) {
        const chosen = state.model.lanes.find((lane) => lane.items.some((item) => item.id === state.selected));
        view.group = chosen ? chosen.group : "";
      }
      refs.tree.replaceChildren(...treeNodes(shownSystems().map((system) => {
        const id = `system-${system.id}`;
        return { id, name: system.title, open: isOpen(id, system.id === view.group), children: () => {
          if (system.branches.length === 1 && !system.branches[0].role) return branchNodes(system, system.branches[0]);
          return system.branches.map((branch) => ({ id: `${id}@${branch.role}`, name: `${SAMPLE_NAMES[branch.role]}那個時刻`,
            open: isOpen(`${id}@${branch.role}`, false), children: () => branchNodes(system, branch) }));
        } };
      })));
      const items = treeItems();
      const stop = items.find((item) => item.dataset.node === view.stop) || items[0];
      if (stop) { stop.tabIndex = 0; if (focused) stop.focus({ preventScroll: true }); }
    }
    /** 上一層：往前第一個層級較淺的節點。 */
    function parentOf(item) {
      const level = Number(item.getAttribute("aria-level"));
      const items = treeItems();
      return items.slice(0, items.indexOf(item)).reverse().find((other) => Number(other.getAttribute("aria-level")) < level) || null;
    }
    const treeItems = () => [...refs.tree.querySelectorAll("[role=treeitem]")];
    function redrawTree() { refs.treeKey = null; drawTree(readingsAt(state.model, shownSystems(), cursor())); }
    function focusNode(item) {
      if (!item) return;
      treeItems().forEach((other) => { other.tabIndex = -1; });
      item.tabIndex = 0;
      view.stop = item.dataset.node;
      item.focus({ preventScroll: true });
      if (typeof item.firstChild.scrollIntoView === "function") item.firstChild.scrollIntoView({ block: "nearest" });
    }
    function toggleNode(item, open) {
      if (!item.hasAttribute("aria-expanded")) return;
      view.opened.set(item.dataset.node, open);
      view.stop = item.dataset.node;
      redrawTree();
    }
    function activateNode(item) {
      if (item.dataset.fetch) { onFetch(item.dataset.fetch, Number(item.dataset.fetchDay)); return; }
      if (!item.dataset.day && !item.hasAttribute("aria-expanded")) return;
      if (!item.dataset.day) { toggleNode(item, item.getAttribute("aria-expanded") !== "true"); return; }
      moveTo(Number(item.dataset.day));
      // 細節欄並排時跟著換；窄螢幕的細節是抽屜，會蓋住正在看的樹，不打開。
      onSelect(item.dataset.period, null);
    }
    function onTreeClick(event) {
      const item = event.target.closest("[role=treeitem]");
      if (!item) return;
      focusNode(item);
      if (event.target.closest(".tl-twist") && item.hasAttribute("aria-expanded")) toggleNode(item, item.getAttribute("aria-expanded") !== "true");
      else activateNode(item);
    }
    function onTreeKey(event) {
      const item = event.target.closest("[role=treeitem]");
      if (!item || event.altKey || event.ctrlKey || event.metaKey) return;
      const items = treeItems();
      const index = items.indexOf(item);
      const open = item.getAttribute("aria-expanded");
      const actions = {
        ArrowDown: () => focusNode(items[index + 1]), ArrowUp: () => focusNode(items[index - 1]),
        Home: () => focusNode(items[0]), End: () => focusNode(items.at(-1)),
        ArrowRight: () => (open === "false" ? toggleNode(item, true) : open === "true" && focusNode(items[index + 1])),
        ArrowLeft: () => (open === "true" ? toggleNode(item, false) : focusNode(parentOf(item))),
        Enter: () => activateNode(item), " ": () => activateNode(item),
      };
      if (!Object.hasOwn(actions, event.key)) return;
      event.preventDefault();
      actions[event.key]();
    }

    // ── 選定的一天 ──
    function ageText(day) { return `${Model.ageOnDay(state.model, day)} 足歲`; }
    /** 直線移動後只更新跟著它變的部分，不重畫泳道。 */
    function update() {
      if (!refs || !state.model) return;
      const model = state.model;
      const day = cursor();
      const isToday = day === model.todayDay;
      const readings = readingsAt(model, shownSystems(), day);
      refs.date.textContent = isoOf(day);
      refs.age.textContent = `${ageText(day)}${isToday ? "・今天" : ""}`;
      refs.change.textContent = changesAt(readings, day).join("；");
      refs.slider.value = String(day);
      refs.slider.setAttribute("aria-valuetext", `${isoOf(day)}，${ageText(day)}${isToday ? "，今天" : ""}`);
      refs.caption.textContent = `${isoOf(day)} 這一天輪到誰`;
      drawReadout(readings);
      drawTree(readings);
      refs.canvas.querySelectorAll(".tl-seg-item").forEach((element) => {
        element.classList.toggle("at-cursor", Number(element.dataset.start) <= day && day < Number(element.dataset.end));
      });
      const edges = boundariesOf(model, shownSystems(), view.jump);
      const off = (element, disabled) => element.setAttribute("aria-disabled", String(disabled));
      off(refs.prev, nextBoundary(edges, day, -1) === null);
      off(refs.next, nextBoundary(edges, day, 1) === null);
      off(refs.today, isToday || !holds(model.domain, model.todayDay));
      drawFlags(day);
    }
    function announce() {
      if (!refs) return;
      const day = cursor();
      const readings = readingsAt(state.model, shownSystems(), day);
      const changes = changesAt(readings, day);
      const text = changes.length ? changes : readings.map(({ system, role, first, second }) => (
        `${system.title}${role ? `（${SAMPLE_NAMES[role]}）` : ""} ${first ? first.label : "沒有期間"}${second && second.kind !== "node" ? `／${second.label}` : ""}`));
      refs.live.textContent = `${isoOf(day)}，${ageText(day)}。${text.join("；")}。`;
    }
    function moveTo(day, speak = true) {
      view.day = clampDay(state.model, day);
      update();
      follow();
      if (speak) announce();
    }
    function jump(direction) {
      const target = nextBoundary(boundariesOf(state.model, shownSystems(), view.jump), cursor(), direction);
      if (target !== null) moveTo(target);
    }
    /** PageUp／PageDown 換到上一個或下一個年界；其餘的鍵照瀏覽器的滑桿（方向鍵一次一天）。 */
    function onSliderKey(event) {
      if (event.key !== "PageUp" && event.key !== "PageDown") return;
      event.preventDefault();
      const target = nextBoundary(boundariesOf(state.model, [], "year"), cursor(), event.key === "PageUp" ? 1 : -1);
      if (target !== null) moveTo(target);
    }

    // ── 播放 ──
    function play() {
      if (playing || reduced()) return;
      const model = state.model;
      const span = model.domain.endDay - model.domain.startDay;
      const perDay = refs.canvas.clientWidth / span;
      const [tick, days] = PLAY_PACE[state.zoom];
      const last = model.domain.endDay - 1;
      if (cursor() >= last) { view.day = model.domain.startDay; }
      const rightEdge = () => (perDay > 0
        ? Math.min(last, Math.floor(model.domain.startDay + (refs.scroll.scrollLeft + refs.scroll.clientWidth) / perDay) - 1) : last);
      // 已在圖的右端：把這一天移到左端，再往後走一整個範圍。
      if (state.zoom !== "life" && (cursor() + days >= rightEdge() || !visible(cursor()))) scrollOwn((cursor() - model.domain.startDay) * perDay - 40);
      const end = rightEdge();
      const handle = win.setInterval(() => {
        const next = cursor() + days;
        if (next < end) { moveTo(next, false); return; }
        moveTo(end, false);
        pause();
      }, tick);
      playing = { handle };
      refs.play.textContent = "暫停";
    }
    function pause() {
      if (!playing) return;
      win.clearInterval(playing.handle);
      playing = null;
      if (refs && refs.play) refs.play.textContent = "播放";
      if (state.model) announce();
    }
    // 播放中的任何操作都停下；按在播放鈕上的由它自己的 click 處理，否則停了又會被同一下重新開始。
    function onUserInput(event) {
      if (!playing) return;
      const onPlay = refs.play && event.target === refs.play;
      if (onPlay && (event.type !== "keydown" || event.key === "Enter" || event.key === " ")) return;
      pause();
    }
    ["pointerdown", "keydown", "wheel", "touchstart"].forEach((type) => doc.addEventListener(type, onUserInput, { capture: true, passive: true }));
    doc.addEventListener("visibilitychange", () => { if (doc.visibilityState === "hidden") pause(); });
    const motion = typeof win.matchMedia === "function" ? win.matchMedia("(prefers-reduced-motion: reduce)") : null;
    if (motion && typeof motion.addEventListener === "function") {
      motion.addEventListener("change", () => { pause(); if (refs && refs.section.isConnected) redraw(""); });
    }
    win.addEventListener("resize", () => { if (refs && refs.section.isConnected && state.model) position(refs.scroll.scrollLeft); });

    // ── 排位置 ──
    function pixelsPerDay(width) {
      const { domain } = state.model;
      if (state.zoom === "life") return width / Math.max(1, domain.endDay - domain.startDay);
      if (state.zoom === "decade") return width / DAYS_PER_DECADE_VIEW;
      const year = state.model.years[state.yearIndex];
      return width / Math.max(1, (year.endDay - year.startDay) * 1.16);
    }
    /** 日序在整條時間軸上的百分比：縮放視窗與列印時，各段跟著畫布一起變寬變窄。 */
    function percent(day) {
      const { startDay, endDay } = state.model.domain;
      return ((Math.min(Math.max(day, startDay), endDay) - startDay) / (endDay - startDay)) * 100;
    }
    /** 量出捲動區寬度後才決定畫布多寬、哪些字寫得下。keepLeft：照舊的捲動位置；不給就把選定的一天移到中間。 */
    function position(keepLeft) {
      const model = state.model;
      const { domain } = model;
      const { scroll, canvas } = refs;
      if (scroll.clientWidth) refs.section.dataset.placed = "";
      const width = Math.max(240, scroll.clientWidth || 0);
      const ppd = pixelsPerDay(width);
      canvas.style.width = state.zoom === "life" ? "100%" : `${Math.ceil((domain.endDay - domain.startDay) * ppd)}px`;
      drawAxis(ppd);
      canvas.querySelectorAll(".tl-seg-item, .tl-gap").forEach((element) => {
        const start = Number(element.dataset.start);
        element.hidden = start >= domain.endDay;
        if (element.hidden) return;
        const left = percent(start);
        const share = percent(Number(element.dataset.end)) - left;
        element.style.left = `${left}%`;
        element.style.width = `calc(${share}% + 1px)`;
        const px = (share / 100) * (domain.endDay - domain.startDay) * ppd;
        element.dataset.size = element.classList.contains("tl-gap") ? (px >= 56 ? "name" : "none") : Model.segmentSize(px, Number(element.dataset.labelLength) || 0);
      });
      canvas.querySelectorAll(".tl-vline").forEach((line) => line.remove());
      if (state.zoom !== "life") model.years.forEach((year) => vline("year", year.startDay));
      const year = model.years[state.yearIndex];
      vline("selected", year.startDay, `第 ${year.n + 1} 年起`);
      if (state.zoom !== "life") vline("selected", year.endDay);
      refs.todayLine = holds(domain, model.todayDay) ? vline("today", model.todayDay) : null;
      refs.cursorLine = vline("cursor", cursor());
      update();
      refreshStops();
      if (keepLeft !== null && keepLeft !== undefined) { scroll.scrollLeft = keepLeft; return; }
      if (state.zoom === "life") { scroll.scrollLeft = 0; return; }
      const centre = view.day !== null || (state.yearIndex === model.currentIndex && state.zoom !== "year")
        ? cursor() : (year.startDay + year.endDay) / 2;
      const target = (centre - domain.startDay) * ppd - width / 2;
      if (view.day !== null) { scrollOwn(target); return; }
      ownLeft = null;
      scroll.scrollLeft = Math.max(0, target);
    }
    function vline(className, day, text) {
      const line = node("div", `tl-vline ${className}`);
      line.style.left = `${percent(day)}%`;
      line.setAttribute("aria-hidden", "true");
      if (text) line.appendChild(node("span", null, text));
      refs.canvas.appendChild(line);
      return line;
    }
    function drawAxis(ppd) {
      const model = state.model;
      const total = (model.domain.endDay - model.domain.startDay) * ppd;
      const ticks = [];
      const tick = (day, first, second, className) => {
        const mark = node("div", `tl-tick${className ? ` ${className}` : ""}`);
        mark.style.left = `${percent(day)}%`;
        if (first) mark.appendChild(node("b", null, first));
        if (second) mark.appendChild(node("span", null, second));
        refs.axis.appendChild(mark);
        ticks.push(mark);
        return mark;
      };
      refs.axis.replaceChildren();
      if (state.zoom === "year") {
        // 上一行寫年界（足歲與日期），下一行寫西元年月。
        model.years.forEach((year) => tick(year.startDay, `${year.n} 足歲　${year.start.localDate}`, null, "is-year"));
        const every = 30 * ppd >= 34 ? 1 : 3;
        const date = new Date(model.domain.startDay * DAY_MS);
        date.setUTCDate(1);
        for (date.setUTCMonth(date.getUTCMonth() + 1); date.getTime() / DAY_MS < model.domain.endDay; date.setUTCMonth(date.getUTCMonth() + 1)) {
          const month = date.getUTCMonth();
          if (month % every === 0) tick(date.getTime() / DAY_MS, null, month ? `${month + 1}月` : String(date.getUTCFullYear()));
        }
        return;
      }
      // 刻度先每年畫一個，量出最寬的標籤（字型由瀏覽器決定，Linux 的 Noto 比 macOS 寬），再只留每 step 年一個：
      // 相鄰兩個標籤之間至少放得下一個標籤。固定的「每 10 年一格」在窄的主欄或寬的字型下會讓年份疊在一起。
      model.years.forEach((year) => tick(year.startDay, String(year.n), year.start.localDate.slice(0, 4)));
      const widest = Math.max(0, ...ticks.map((mark) => mark.scrollWidth || 0));
      // 量不到寬度（尚未排版）時以字數估：數字約 0.6em。
      const labelPx = (widest > 0 ? widest : 42) + 6;
      const step = [1, 2, 5, 10, 20, 25, 50].find((every) => every * 365.25 * ppd >= labelPx) || 50;
      model.years.forEach((year, index) => {
        const mark = ticks[index];
        const fits = total <= 0 || (year.startDay - model.domain.startDay) * ppd + labelPx <= total;
        if (year.n % step === 0 && fits) return;
        if (year.n % (step / 2) === 0) mark.replaceChildren();
        else mark.remove();
      });
    }
    /** 直線上的日期與「今天」兩個小標：靠兩端時往內收，兩者太近時只留日期。 */
    function drawFlags(day) {
      if (!refs.cursorLine) return;
      const model = state.model;
      refs.cursorLine.style.left = `${percent(day)}%`;
      if (refs.todayLine) refs.todayLine.hidden = day === model.todayDay;
      const flag = (className, at, text) => {
        const share = percent(at);
        const element = node("span", className, text);
        element.style.left = `${share}%`;
        element.style.transform = `translateX(-${share}%)`;
        return element;
      };
      const flags = [flag("tl-flag-cursor", day, isoOf(day))];
      const px = Math.abs(percent(day) - percent(model.todayDay)) / 100 * refs.canvas.clientWidth;
      if (holds(model.domain, model.todayDay) && px > 100) flags.push(flag("tl-flag-today", model.todayDay, "今天"));
      refs.flags.replaceChildren(...flags);
      refs.flags.setAttribute("aria-hidden", "true");
    }
    function offsetOf(day) { return (percent(day) / 100) * refs.canvas.clientWidth; }
    function visible(day) {
      const inside = offsetOf(day) - refs.scroll.scrollLeft;
      const margin = refs.scroll.clientWidth * 0.08;
      return inside >= margin && inside <= refs.scroll.clientWidth - margin;
    }
    function scrollOwn(left) {
      refs.scroll.scrollLeft = Math.max(0, left);
      ownLeft = refs.scroll.scrollLeft;
    }
    /** 直線走出看得見的範圍時才捲動，把它放回中間。 */
    function follow() {
      if (state.zoom === "life" || !refs.scroll.clientWidth || visible(cursor())) return;
      scrollOwn(offsetOf(cursor()) - refs.scroll.clientWidth / 2);
    }
    function onScroll() {
      // 紙本版面把圖改寬或改窄也會送捲動：不是使用者捲的，不去取第二層。
      if (state.printing) return;
      if (scrollTimer !== null) win.clearTimeout(scrollTimer);
      scrollTimer = win.setTimeout(() => {
        scrollTimer = null;
        if (!state.model || state.zoom === "life" || !refs || !refs.section.isConnected) return;
        const { scroll } = refs;
        if (ownLeft !== null && Math.abs(scroll.scrollLeft - ownLeft) < 1) return;
        ownLeft = null;
        const width = Math.max(240, scroll.clientWidth || 0);
        const ppd = pixelsPerDay(width);
        const from = state.model.domain.startDay + scroll.scrollLeft / ppd;
        onVisible(Math.floor(from), Math.ceil(from + width / ppd));
      }, SCROLL_SETTLE_MS);
    }

    // ── 泳道的鍵盤 ──
    // 每條泳道只有一個 Tab 停點：選取中的那段，否則是選定那一天的那一段，否則第一段。
    const lanePeriods = (row) => [...row.querySelectorAll(".tl-seg-item:not([hidden])")];
    function refreshStops() {
      const day = cursor();
      refs.canvas.querySelectorAll(".tl-lane").forEach((row) => {
        const items = lanePeriods(row);
        items.forEach((item) => { item.tabIndex = -1; });
        const stop = items.find((item) => item.dataset.item === state.selected)
          || items.find((item) => Number(item.dataset.start) <= day && day < Number(item.dataset.end)) || items[0];
        if (stop) stop.tabIndex = 0;
      });
    }
    function onLaneKey(event) {
      const current = event.target.closest && event.target.closest(".tl-seg-item");
      if (!current) return;
      const row = current.closest(".tl-lane");
      const items = lanePeriods(row);
      const index = items.indexOf(current);
      let target = null;
      if (event.key === "ArrowRight") target = items[index + 1];
      else if (event.key === "ArrowLeft") target = items[index - 1];
      else if (event.key === "Home") target = items[0];
      else if (event.key === "End") target = items[items.length - 1];
      else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        const rows = [...body.querySelectorAll(".tl-lane")];
        const other = rows[rows.indexOf(row) + (event.key === "ArrowDown" ? 1 : -1)];
        if (other) {
          const day = Number(current.dataset.start);
          const candidates = lanePeriods(other);
          target = candidates.find((candidate) => Number(candidate.dataset.start) <= day && day < Number(candidate.dataset.end))
            || candidates.find((candidate) => Number(candidate.dataset.start) >= day) || candidates[candidates.length - 1];
        }
      } else { return; }
      event.preventDefault();
      if (!target) return;
      const targetRow = target.closest(".tl-lane");
      lanePeriods(targetRow).forEach((candidate) => { candidate.tabIndex = -1; });
      target.tabIndex = 0;
      target.focus({ preventScroll: true });
      if (typeof target.scrollIntoView === "function") {
        target.scrollIntoView({ block: "nearest", inline: "nearest", behavior: reduced() ? "auto" : "smooth" });
      }
    }
    function clear() {
      if (playing) win.clearInterval(playing.handle);
      if (scrollTimer !== null) win.clearTimeout(scrollTimer);
      playing = null;
      scrollTimer = null;
      ownLeft = null;
      refs = null;
      view = fresh();
    }
    return Object.freeze({
      sections, position, clear, pause,
      // 換了年度：選定的一天回到那一年的參考日（今年是今天，其他年度是那一年的第一天）。
      followYear: () => { view.day = null; },
      sync: () => { if (refs && refs.section.isConnected) refs.rows.querySelectorAll("button").forEach((entry) => { entry.disabled = state.stale; }); },
    });
  }

  return Object.freeze({ create, SAMPLE_NAMES, systemsOf, gapsOf, readingsAt, boundariesOf, nextBoundary, cyclesOf, clampDay, isoOf });
});
