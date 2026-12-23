// 結果上方的「計算設定」：一列小鈕，各自打開一個小選單，換了就在原地重算。
//
// 表單的控制項是唯一的出處：小鈕上的字從表單讀，選了一項就改表單上那一個控制項、送出它自己的 change，之後走的是與
// 使用者在表單上改動相同的路（選項、相依狀態、結果綁定）。這裡不存第二份選項，也不自己組請求。

// 每一次重算至少是一個本命請求加一個時間主星請求，時間主星回來後還會取第二層。伺服器每個位址每分鐘收 30 個排盤請求：
// 連續改動先併成一次，24 秒內最多重算 3 次，再改的等到那時一起算。
const RECOMPUTE_QUIET_MS = 400;
const RECOMPUTE_WINDOW_MS = 24000;
const RECOMPUTE_PER_WINDOW = 3;
/** 純函式：離下一次重算還要等多久。times 是先前幾次重算開始的時刻（由舊到新）。 */
function recomputeDelay(now, times) {
  const oldest = times.at(-RECOMPUTE_PER_WINDOW);
  return oldest === undefined ? RECOMPUTE_QUIET_MS : Math.max(RECOMPUTE_QUIET_MS, oldest + RECOMPUTE_WINDOW_MS - now);
}

const settingsRow = el("result-settings");
const settingsStatus = el("result-settings-status");
const recompute = { timer: null, times: [], retryAt: 0 };

const optionText = (option) => option.textContent.split("　")[0].trim();
const chosenText = (select) => (select.selectedOptions[0] ? optionText(select.selectedOptions[0]) : "");
const bare = (text) => text.replace(/（[^（）]*）$/, "");
function changeControl(control, value) {
  if (control.value === value) return;
  control.value = value;
  control.dispatchEvent(new Event("change", { bubbles: true }));
}
const selectChoices = (select) => [...select.options].map((option) => ({
  value: option.value, text: optionText(option), group: option.parentElement.tagName === "OPTGROUP" ? option.parentElement.label : "",
}));

const HOUSE = () => el("opt-house_system");
const BOUNDS = () => el("opt-bounds_profile");
const TIMELORD_CONTROLS = Object.freeze([
  ["annual-fir-node", "法達夜盤的交點"], ["annual-zr-year", "黃道釋放的一年"], ["annual-dec-profile", "十年期的起點"], ["annual-dec-planet", "起點行星"],
]);
const precisionInput = (value) => form.querySelector(`input[name="precision"][value="${value}"]`);

/**
 * 每一顆小鈕：value（鈕上的字）、choices（單選清單）與 pick（改表單上的哪一個控制項）；沒有 choices 的由 panel 自己畫。
 * shown 是 false 時這個模式不列。
 */
const SETTING_CHIPS = Object.freeze([
  {
    id: "house", label: "宮位制", value: () => bare(chosenText(HOUSE())),
    control: HOUSE, choices: () => selectChoices(HOUSE()), current: () => HOUSE().value, pick: (value) => changeControl(HOUSE(), value),
  },
  {
    id: "zodiac", label: "黃道", value: () => (zodiacSelect.value === "sidereal" ? `恆星・${bare(chosenText(ayanamsaSelect))}` : "回歸"),
    choices: () => [{ value: "tropical", text: "回歸黃道", group: "" },
      ...selectChoices(ayanamsaSelect).map((entry) => ({ ...entry, group: "恆星黃道（歲差校正）" }))],
    current: () => (zodiacSelect.value === "sidereal" ? ayanamsaSelect.value : "tropical"),
    pick: (value) => {
      if (value !== "tropical") changeControl(ayanamsaSelect, value);
      changeControl(zodiacSelect, value === "tropical" ? "tropical" : "sidereal");
    },
  },
  // 界只在「古典判斷」一章看得到：沒有那一章的模式不列，免得改了什麼都沒變。
  {
    id: "bounds", label: "界", value: () => bare(chosenText(BOUNDS())), shown: () => pageState.resultMode.chapters.includes("classical"),
    control: BOUNDS, choices: () => selectChoices(BOUNDS()), current: () => BOUNDS().value, pick: (value) => changeControl(BOUNDS(), value),
  },
  {
    id: "precision", label: "時刻", value: () => ({ exact: "精確", approximate_hour: "約略小時", date_only: "只有日期" })[currentPrecision()],
    choices: () => ["exact", "approximate_hour", "date_only"].map((value) => ({
      value, text: precisionInput(value).closest("label").querySelector("b").textContent, group: "" })),
    current: currentPrecision,
    pick: (value) => {
      const input = precisionInput(value);
      input.checked = true;
      input.dispatchEvent(new Event("change", { bubbles: true }));
    },
  },
  { id: "timelords", label: "時間主星", value: timelordChipValue, shown: () => pageState.resultMode.chapters.includes("timelords"), panel: timelordPanel },
  { id: "timezone", label: "時區", value: () => el("timezone").value.trim(), panel: birthPanel },
]);

function timelordChipValue() {
  const changed = TIMELORD_CONTROLS.slice(0, 3).filter(([id]) => !el(id).options[el(id).selectedIndex].defaultSelected).length;
  return changed ? `改了 ${changed} 項` : "預設";
}
function timelordPanel(host) {
  host.append(...TIMELORD_CONTROLS.map(([id, label]) => {
    const source = el(id);
    const field = make("div", "field");
    const select = markNoRestore(document.createElement("select"));
    select.id = `chip-${id}`;
    select.append(...[...source.options].map((option) => { const copy = document.createElement("option"); copy.value = option.value; copy.textContent = option.textContent; return copy; }));
    const name = make("label", undefined, label);
    name.htmlFor = select.id;
    select.addEventListener("change", () => changeControl(source, select.value));
    field.append(name, select);
    return field;
  }), make("p", "note", "只重排時間主星，本命盤不必重算。每一項的意思寫在「時間主星」一章。"));
}
function birthPanel(host) {
  const button = make("button", "ghost small", "回表單改時間或地點");
  button.type = "button";
  button.addEventListener("click", () => {
    closeSettingPanels();
    el("chart-form").scrollIntoView({ block: "start", behavior: scrollBehavior() });
    el("birth-date").focus({ preventScroll: true });
  });
  host.append(make("p", "note", "時區跟著出生地，照當地當年的規則換算成世界時。要改，請回表單改出生地或時間，再按「開始排盤」。"), button);
}

// ── 畫出：頁面載入時建一次，之後只換字與勾選；重算時小選單可以一直開著，逐項比較。 ──
const settingNodes = new Map();
function settingChoice(chip, entry, name) {
  const label = document.createElement("label");
  const input = document.createElement("input");
  input.type = "radio";
  input.name = name;
  input.value = entry.value;
  input.addEventListener("change", () => { if (input.checked) chip.pick(input.value); });
  label.append(input, make("span", undefined, entry.text));
  return label;
}
function buildSettingChips() {
  const host = el("result-settings-chips");
  SETTING_CHIPS.forEach((chip) => {
    const wrap = make("div", "setting-chip");
    const value = make("b");
    const face = make("button", "setting-chip-face");
    face.type = "button";
    face.id = `chip-${chip.id}`;
    face.setAttribute("aria-expanded", "false");
    face.setAttribute("aria-controls", `chip-${chip.id}-panel`);
    face.append(make("span", undefined, chip.label), " ", value);
    const panel = make("fieldset", "setting-panel");
    panel.id = `chip-${chip.id}-panel`;
    panel.hidden = true;
    panel.append(make("legend", undefined, chip.label));
    if (chip.panel) chip.panel(panel);
    else {
      let group = "";
      chip.choices().forEach((entry) => {
        if (entry.group && entry.group !== group) panel.append(make("p", "setting-group", entry.group));
        group = entry.group;
        panel.append(settingChoice(chip, entry, `chip-${chip.id}-value`));
      });
    }
    const close = make("button", "ghost small setting-close", "關閉");
    close.type = "button";
    close.addEventListener("click", () => closeSettingPanels({ refocus: true }));
    panel.append(close);
    face.addEventListener("click", () => {
      const open = panel.hidden;
      closeSettingPanels();
      if (!open) return;
      panel.hidden = false;
      face.setAttribute("aria-expanded", "true");
      // 靠右的小鈕：選單改從右邊對齊，不超出內容欄。
      panel.classList.remove("is-end");
      panel.classList.toggle("is-end", panel.getBoundingClientRect().right > settingsRow.getBoundingClientRect().right + 1);
      const first = panel.querySelector("input:checked, select, button");
      if (first) first.focus({ preventScroll: true });
      panel.scrollIntoView({ block: "nearest", behavior: "instant" });
    });
    wrap.append(face, panel);
    settingNodes.set(chip.id, { chip, wrap, value, face, panel });
    host.append(wrap);
  });
}
/** 小鈕與選單照表單目前的樣子重寫；表單任何一處改動之後都會呼叫（noteFormChanged）。 */
function refreshSettingChips() {
  if (!settingNodes.size || !pageState.resultMode) return;
  settingNodes.forEach(({ chip, wrap, value, panel }) => {
    wrap.hidden = Boolean(chip.shown) && !chip.shown();
    const text = chip.value();
    if (value.textContent !== text) value.textContent = text;
    if (chip.current) panel.querySelectorAll("input").forEach((input) => {
      input.checked = input.value === chip.current();
      input.disabled = Boolean(chip.control) && chip.control().disabled;
    });
  });
  TIMELORD_CONTROLS.forEach(([id]) => {
    const copy = el(`chip-${id}`);
    copy.value = el(id).value;
    if (id === "annual-dec-planet") copy.closest(".field").hidden = el("annual-dec-profile").value !== "user_selected_planet_v1";
  });
}
function closeSettingPanels({ refocus = false } = {}) {
  settingNodes.forEach(({ face, panel }) => {
    if (panel.hidden) return;
    panel.hidden = true;
    face.setAttribute("aria-expanded", "false");
    if (refocus) face.focus({ preventScroll: true });
  });
}
// 捕獲階段先處理：選單開著時 Esc 只關選單，不連帶清除星盤上的標示。
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || event.defaultPrevented || !settingsRow.querySelector(".setting-panel:not([hidden])")) return;
  event.preventDefault();
  closeSettingPanels({ refocus: true });
}, true);
document.addEventListener("pointerdown", (event) => { if (!event.target.closest || !event.target.closest(".setting-chip")) closeSettingPanels(); });

// ── 重算 ──
function sayRecompute(text, tone = "info") { settingsStatus.replaceChildren(text); settingsStatus.dataset.tone = tone; }
function forgetRecompute() {
  window.clearTimeout(recompute.timer);
  recompute.timer = null;
  recompute.retryAt = 0;
  pageState.recomputing = false;
  sayRecompute("");
}
/** 小鈕改了表單：等手停下來再算一次。路上的那一次作廢，它回來也不會畫出。 */
function scheduleRecompute() {
  if (pageState.boundInputSignature === null) return;
  invalidateAttempt();
  lifecycle.abortActiveRequest();
  submitButton.disabled = false;
  window.clearTimeout(recompute.timer);
  pageState.recomputing = true;
  refreshResultBinding();
  const now = Date.now();
  recompute.times = recompute.times.filter((at) => now - at < RECOMPUTE_WINDOW_MS);
  const wait = Math.max(recomputeDelay(now, recompute.times), recompute.retryAt - now);
  sayRecompute(wait > 1000 ? `約 ${Math.ceil(wait / 1000)} 秒後重算；這段時間再改的會一起算。` : "重算中…");
  recompute.timer = window.setTimeout(recomputeInPlace, wait);
}
function recomputeInPlace() {
  recompute.timer = null;
  recompute.retryAt = 0;
  const built = buildPayload();
  if (!built.ok) {
    failRecompute(`${built.missing.length ? `還缺${built.missing.join("、")}` : built.invalid.join("；")}。`, { toForm: built.fields[0] });
    return;
  }
  const signature = inputSignature(built.payload);
  // 改了又改回來：畫面上那一份就是答案；時間主星在改動時停下了，沒有的話補排。
  if (signature === pageState.boundInputSignature) {
    pageState.recomputing = false;
    refreshResultBinding();
    sayRecompute("");
    const panel = annualPanel();
    if (el("plan-timelords").checked && panel && !panel.snapshot().hasModel) panel.load();
    return;
  }
  recompute.times.push(Date.now());
  sayRecompute("重算中…");
  submitButton.disabled = true;
  submitPayload(built.payload, beginAttempt(), signature, true);
}
/** 沒有算成：畫面留著改動前的結果並標成過期（複製與下載停用），原因與下一步寫在小鈕旁邊。 */
function failRecompute(message, { retryMs = null, toForm = null } = {}) {
  pageState.recomputing = false;
  refreshResultBinding();
  sayRecompute(`沒有重算：${message}畫面仍是改動前的結果。`, "error");
  if (toForm) {
    const button = make("button", "ghost small", "到表單補上");
    button.type = "button";
    button.addEventListener("click", () => {
      closeSettingPanels();
      unfoldForm(toForm);
      toForm.scrollIntoView({ block: "center", behavior: scrollBehavior() });
      toForm.focus({ preventScroll: true });
    });
    settingsStatus.append(" ", button);
    return;
  }
  if (retryMs === null) return;
  const button = make("button", "ghost small", retryMs ? `${Math.ceil(retryMs / 1000)} 秒後可再試` : "再試一次");
  button.type = "button";
  button.disabled = retryMs > 0;
  recompute.retryAt = Date.now() + retryMs;
  if (retryMs) window.setTimeout(() => { button.disabled = false; button.textContent = "再試一次"; }, retryMs);
  button.addEventListener("click", scheduleRecompute);
  settingsStatus.append(" ", button);
}
function refuseRecompute(response, body) {
  const { detail, code } = refusalOf(body);
  const seconds = Number(response.headers.get("Retry-After"));
  const again = response.status === 429 || response.status >= 500;
  const actions = again ? [] : window.ClientContext.apiErrorActions(response.status, null, code).slice(0, 1);
  failRecompute([window.ClientContext.formatApiError(detail, response.status), ...actions].join(""),
    { retryMs: again ? (seconds > 0 && seconds <= 3600 ? seconds * 1000 : 0) : null });
}
/** 原地換上新結果：高度先撐住，換完再放開，並把這一列放回原來的位置；開著的小選單與焦點都不動。 */
function holdResultPlace() {
  const top = settingsRow.getBoundingClientRect().top;
  results.style.minHeight = `${results.offsetHeight}px`;
  return () => {
    results.style.minHeight = "";
    window.scrollBy({ top: settingsRow.getBoundingClientRect().top - top, behavior: "instant" });
  };
}

settingsRow.addEventListener("change", (event) => {
  // 時間主星的選項由那一章自己重排（timelords.js），本命盤不受影響。
  if (event.target.closest("#chip-timelords-panel")) { refreshSettingChips(); return; }
  refreshSettingChips();
  scheduleRecompute();
});
el("annual-options").addEventListener("change", refreshSettingChips);
