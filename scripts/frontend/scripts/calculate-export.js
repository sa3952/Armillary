
function writeToClipboard(text, okMessage, anchor) {
  const clipboard = navigator.clipboard;
  if (!clipboard || typeof clipboard.writeText !== "function") {
    reportAt(anchor, "這個瀏覽器不允許頁面寫入剪貼簿；請改用下載。", "error");
    return;
  }
  clipboard.writeText(text).then(
    () => reportAt(anchor, okMessage, "info"),
    // 平台丟出的 error.message 是英文的內部訊息，對中文介面的使用者沒有可行動內容。這裡的失敗原因對使用者只有一種意義：
    // 這條路走不通，改用下載。原始訊息不丟掉，但留在 console 給回報用，不佔畫面。
    (error) => {
      if (error) console.warn("clipboard.writeText 失敗", error);
      reportAt(anchor, "瀏覽器這次沒有允許寫入剪貼簿；請改用下載。", "error");
    }
  );
}

function copySection(sectionId, anchor) {
  let text;
  try {
    requireExportableDocument();                   // 清除後或表單改動後這裡就會拋
    const snapshot = sectionSnapshots.get(sectionId);
    if (!snapshot) throw new Error("找不到這一段的結果資料，請重新計算後再複製。");
    text = window.ChartExport.renderSectionText(snapshot);
  } catch (error) { reportAt(anchor, `複製失敗：${error.message}`, "error"); return; }
  writeToClipboard(text, "已複製本區。", anchor);
}

// 結果訊息報在按下的那顆按鈕旁：首屏的常用匯出與最下方的完整工具列各報各的。
function copyAll(button) {
  let text;
  try {
    const mode = selectedExportMode();
    const canonical = requireExportableDocument(mode);
    text = window.ChartExport.renderPlainText(window.ChartExport.projectOutputDocument(canonical, mode));
  } catch (error) { reportAt(button, `複製失敗：${error.message}`, "error"); return; }
  writeToClipboard(text, "已複製所選內容。", button);
}

// 檔名的兩個來源：這份結果算出來的時間（不是出生時間），與匯出選單裡可不填的「個案代號」。都只在本機組檔名，不送出。
function exportNaming() {
  const label = el("export-case-label");
  return { at: pageState.computedAt || null, caseLabel: label ? label.value : "" };
}

function downloadExport(format, button) {
  let canonical;
  const mode = selectedExportMode();
  try { canonical = requireExportableDocument(mode); } catch (error) { reportAt(button, `下載失敗：${error.message}`, "error"); return; }
  const outcome = window.ChartExport.runDownloadAction(canonical, format, deliverArtifact, mode, exportNaming());
  reportAt(
    button, outcome.ok ? `已產生 ${format.toUpperCase()} 檔案。` : `下載失敗：${outcome.error_message}`, outcome.ok ? "info" : "error"
  );
}

// 本命盤與時間主星表一次存下，內容與各自單獨下載的相同。兩份都產生成功才交給瀏覽器，不會只存到一份而不自知。
function downloadBoth(format, button) {
  let artifacts;
  try {
    const mode = selectedExportMode();
    const canonical = requireExportableDocument(mode);
    const panel = annualPanel();
    const table = panel ? panel.tableArtifact(format) : null;
    if (!table) throw new Error("時間主星還沒排出。請到「時間主星」一章排出後再按；只要本命盤，用「匯出」選單。");
    const natal = window.ChartExport.buildDownloadArtifact(canonical, format, mode, exportNaming());
    // 時間主星表單獨下載時檔名固定；這裡跟著本命盤的檔名，兩份看得出是同一張盤，存另一張盤時也不會同名。
    artifacts = [natal, { ...table, filename: natal.filename.replace(/(?=\.[^.]+$)/, "-time-lords") }];
  } catch (error) { reportAt(button, `下載失敗：${error.message}`, "error"); return; }
  const name = artifacts[1].format_name;
  // iOS Safari 一次只留一個下載，連送兩個時先送的那個會不見，隔一會兒再送也一樣；分享面板一次收下兩個檔。
  const files = artifacts.map((artifact) => new File([artifact.content], artifact.filename, { type: artifact.mime_type }));
  if (window.matchMedia?.("(pointer: coarse)").matches && navigator.canShare?.({ files })) {
    navigator.share({ files }).then(
      () => reportAt(button, `已交出兩個 ${name} 檔案：本命盤與時間主星表。`, "info"),
      (error) => {
        if (error.name === "AbortError") { reportAt(button, "已取消，沒有存檔。", "info"); return; }
        reportAt(button, "下載失敗：系統的分享面板沒有開啟。請到「收據與匯出」與「時間主星」兩章分別下載。", "error");
      }
    );
    return;
  }
  artifacts.forEach(deliverArtifact);
  reportAt(button, `已產生兩個 ${name} 檔案：本命盤與時間主星表。只看到一個時，請到「收據與匯出」與「時間主星」兩章分別下載。`, "info");
}

// 作業版 Markdown：只含勾選的章（input[name="export-work-chapter"]，值是章 id）。區段取自畫面上那一章實際放了哪些區塊，
// 與使用者看到的分章一致。
function workingSectionIds() {
  const ids = [];
  document.querySelectorAll('input[name="export-work-chapter"]:checked').forEach((box) => {
    const chapter = chapterNodes.get(box.value);
    if (!chapter) return;
    chapter.querySelectorAll("section.result-section[id^='section-']").forEach((node) => ids.push(node.id.slice("section-".length)));
  });
  return ids;
}
function downloadWorking(button) {
  const mode = selectedExportMode();
  try {
    const canonical = requireExportableDocument(mode);
    deliverArtifact(window.ChartExport.buildWorkingMarkdown(canonical, workingSectionIds(), mode, exportNaming()));
  } catch (error) { reportAt(button, `下載失敗：${error.message}`, "error"); return; }
  reportAt(button, "已產生作業版 Markdown。", "info");
}

document.querySelectorAll("[data-copy], [data-quick-copy]").forEach((button) => {
  button.addEventListener("click", () => copyAll(button));
});

document.querySelectorAll("[data-download]").forEach((button) => {
  button.addEventListener("click", () => downloadExport(button.dataset.download, button));
});
document.querySelectorAll("[data-download-both]").forEach((button) => {
  button.addEventListener("click", () => downloadBoth(button.dataset.downloadBoth, button));
});
document.querySelectorAll("[data-download-work]").forEach((button) => {
  button.addEventListener("click", () => downloadWorking(button));
});

function deliverArtifact(artifact) {
  lifecycle.deliverDownload(document, new Blob([artifact.content], { type: artifact.mime_type }), artifact.filename);
}

// 列印鈕：完整結果或一頁摘要。按下時寫下這次要印哪一種，beforeprint 取用；瀏覽器選單與
// Ctrl/⌘+P 不經過按鈕，沒有寫下的就是完整列印。
const PRINT_MODE = Object.freeze({ FULL: "full", BRIEF: "brief" });
function printFromButton(event) {
  try { requireExportableDocument(); }
  catch (error) { setStatus(`無法列印：${error.message}`, "error"); return; }
  pageState.pendingPrintMode = event.currentTarget.dataset.printMode === PRINT_MODE.BRIEF ? PRINT_MODE.BRIEF : PRINT_MODE.FULL;
  results.dataset.printMode = pageState.pendingPrintMode;
  window.print();
}
document.querySelectorAll("button[data-print-mode]").forEach((button) => { button.addEventListener("click", printFromButton); });

// 列印（含瀏覽器選單的列印與 Ctrl/⌘+P）前展開結果區所有摺疊區塊——技術細節、長區、收據與軌跡——否則存成的 PDF 只有摘要；
// 列印後還原使用者原本的展開狀態。瀏覽器選單與 Ctrl/⌘+P 不經過列印鈕，beforeprint 也無法取消列印，所以這裡套用與列印
// 鈕、複製、下載同一個守衛（requireExportableDocument）：結果已不對應目前輸入時，標記 data-print-withheld，列印樣式只留
// 下 stale 說明，不把改動前的結果當成目前的結果印出。一頁摘要只印首屏的圖與速覽、位置表與收據身分（calculate.css 依
// #results 的 data-print-mode）；出生日期、時間、地點與時間收據一行只在勾選「摘要加印…」時印（data-print-input），也不
// 展開摺疊。
function endPrint() {
  const panel = annualPanel();
  if (panel) panel.endPrint();
  if (pageState.restorePrintExpansion) pageState.restorePrintExpansion();
  pageState.restorePrintExpansion = null;
  delete results.dataset.printWithheld;
  delete results.dataset.printMode;
  delete results.dataset.printInput;
  clearPrintInputSummary();
  printBriefTables.querySelectorAll(".print-brief-timelords").forEach((node) => node.remove());
}
// 紙本版面比畫面短得多，捲動位置在列印時被壓到紙本的高度，還原展開後也回不去：記下視窗中央那個元素，印完把它放回原位。
// 一次列印可能送兩次 beforeprint，只記第一次（那時還是畫面版面）。記不到位置也不能擋住列印。
function holdPrintView() {
  if (pageState.printView) return;
  const node = document.elementFromPoint?.((window.innerWidth || 0) / 2, (window.innerHeight || 0) / 2);
  if (node) pageState.printView = { node, top: node.getBoundingClientRect().top };
}
// iOS Safari 在產生預覽時就送 afterprint，頁面仍是紙本版面；使用者關掉列印面板、畫面版面真正回來是幾秒後的事。所以
// afterprint 時若已是畫面版面就立刻放回（桌面行為不變），否則留著記下的位置，等 print 媒體查詢轉為不符合，或安全逾時，
// 先到的那個放回，且每次列印只放回一次。
const PRINT_VIEW_TIMEOUT_MS = 4000;
function returnToPrintView() {
  const held = pageState.printView;
  pageState.printView = null;
  if (!held) return;
  const put = () => window.scrollBy({ top: held.node.getBoundingClientRect().top - held.top, behavior: "instant" });
  put();
  // 有的瀏覽器在 afterprint 之後才換回畫面版面。
  window.requestAnimationFrame(put);
}
function returnToPrintViewOnce() {
  if (!pageState.printView) return;
  window.clearTimeout(pageState.printViewTimer);
  pageState.printViewTimer = null;
  returnToPrintView();
}
function returnAfterPrint() {
  if (!pageState.printView) return;
  const query = window.matchMedia?.("print");
  if (!query || !query.matches) { returnToPrintViewOnce(); return; }
  if (!pageState.printViewWatching) {
    pageState.printViewWatching = true;
    query.addEventListener?.("change", (event) => { if (!event.matches) returnToPrintViewOnce(); });
  }
  // 逾時只是 change 沒送時的後備：面板還開著（仍是紙本版面）就再等一輪，不在紙本版面上放回。
  const fallback = () => { if (query.matches) pageState.printViewTimer = window.setTimeout(fallback, PRINT_VIEW_TIMEOUT_MS); else returnToPrintViewOnce(); };
  window.clearTimeout(pageState.printViewTimer);
  pageState.printViewTimer = window.setTimeout(fallback, PRINT_VIEW_TIMEOUT_MS);
}
window.addEventListener("beforeprint", () => {
  holdPrintView();
  placeWheel({ printing: true });
  // 按鈕寫下的模式維持到 afterprint：有的瀏覽器（Chromium 存成 PDF）在一次列印裡會再送一次
  // beforeprint，不能因此退回完整列印。
  const mode = pageState.pendingPrintMode || (results.dataset.printMode === PRINT_MODE.BRIEF ? PRINT_MODE.BRIEF : PRINT_MODE.FULL);
  pageState.pendingPrintMode = null;
  endPrint();
  try { requireExportableDocument(); } catch (_error) { results.dataset.printWithheld = "true"; return; }
  results.dataset.printMode = mode;
  if (mode === PRINT_MODE.BRIEF) renderBriefTimelords();
  if (mode === PRINT_MODE.BRIEF && !printBriefInput.checked) return;
  fillPrintInputSummary();
  results.dataset.printInput = "true";
  if (mode === PRINT_MODE.BRIEF) return;
  // 時間主星與本命盤印在同一份：不必先打開那一章。年表的十年不展開：打開一段十年會向伺服器取它的第二層，列印不可以送請求。
  const panel = annualPanel();
  if (panel) panel.preparePrint();
  // 「第一次看星盤？」的導覽不印（calculate.css），也不展開。
  pageState.restorePrintExpansion = window.ChartExport.printExpansion(results.querySelectorAll("details:not(.tl-decade):not(.first-time)"));
});
window.addEventListener("afterprint", () => { pageState.pendingPrintMode = null; endPrint(); placeWheel(); returnAfterPrint(); });

// 列印的輸入摘要：列印藏起表單，紙上只剩結果，看不出是哪一組輸入算的。列印前把表單上「畫面看得到」的值抄成一張摘要：被
// 精度收起的時分秒、收起的手動座標不印，只印使用者已經在畫面上看到的東西。結果與輸入一致才會走到這裡（上面的匯出守
// 衛），所以表單值就是算出這份結果的輸入。列印後清空，不在頁面上多留一份輸入。紙上沒有工具列，下載鈕旁的匯出隱私提示印
// 不出來；摘要列出了精確座標，所以摘要在頁面上帶著自己那一句寫給紙本的隱私提示（#print-privacy-note）。
const printSummaryList = el("print-input-summary").querySelector("dl");

function clearPrintInputSummary() { printSummaryList.replaceChildren(); }

/** 畫面上看得到：沒有 hidden 的祖先；在收起的 <details> 裡則只有它自己的 summary 看得到。 */
function shownOnScreen(node) {
  let child = null;
  for (let cursor = node; cursor; cursor = cursor.parentElement) {
    if (cursor.hidden) return false;
    if (cursor.tagName === "DETAILS" && !cursor.open && !(child && child.tagName === "SUMMARY")) return false;
    child = cursor;
  }
  return true;
}

function fieldLabel(id) {
  const label = form.querySelector(`label[for="${id}"]`).cloneNode(true);
  label.querySelectorAll(".en").forEach((node) => node.remove());
  return label.textContent.trim();
}

function printInputEntries() {
  const entries = [];
  const add = (term, value) => { if (value) entries.push([term, value]); };
  const shownField = (id) => { const input = el(id); return shownOnScreen(input) && input.value.trim() ? input.value.trim() : ""; };
  const precision = form.querySelector('input[name="precision"]:checked');
  if (precision) add("出生時刻把握程度", precision.closest("label").querySelector("b").textContent.trim());
  const dateRead = readDateField();
  const typedDate = datePartInputs().map((input) => input.value.trim()).join("");
  add(el("date-legend").textContent.trim(), dateRead.state === RI.STATES.VALUE ? dateRead.value.iso : typedDate);
  ["hour", "minute", "second"].forEach((id) => add(fieldLabel(id), shownField(id)));
  // 選了目錄地點時，收據是畫面上的地點、座標與時區；手動欄位展開時以欄位為準。
  const receipt = new Map();
  if (shownOnScreen(el("place-receipt"))) {
    el("place-receipt-body").querySelectorAll("dt").forEach((term) => {
      // 收據的欄名後面接並列的英文代碼（span.en），比對時只取中文欄名。
      const own = term.cloneNode(true);
      own.querySelectorAll(".en").forEach((node) => node.remove());
      receipt.set(own.textContent.trim(), term.nextElementSibling.textContent);
    });
  }
  add("地點", receipt.get("地點"));
  [["latitude", "緯度"], ["longitude", "經度"], ["timezone", "時區"]].forEach(([id, receiptTerm]) => {
    add(fieldLabel(id), shownField(id) || receipt.get(receiptTerm));
  });
  add(fieldLabel("altitude"), shownField("altitude"));
  add("計算口徑", el("mode-summary").textContent.trim());
  return entries;
}

function fillPrintInputSummary() {
  printSummaryList.replaceChildren(...printInputEntries().flatMap(([term, value]) => {
    const dt = document.createElement("dt");
    dt.textContent = term;
    const dd = document.createElement("dd");
    dd.textContent = value;
    return [dt, dd];
  }));
}

// 一頁摘要：算完時填入收據身分（與純文字匯出開頭同一組字：三個契約版本、計算模式、出生時刻把握程度）與位置表
// （ChartViewModel.printBriefRows：每一格是畫面上同名表格的原字）。兩者都是畫面上已有的衍生值，不含輸入；輸入摘要只在列
// 印當下、勾選時由 beforeprint 填入。清除、重新計算與 pagehide 時清空，勾選框回到不勾。紙上位置表排在圖的右邊
// （calculate.css），一張表就放得下。
const printBriefReceipt = el("print-brief-receipt");
const printBriefTables = el("print-brief-tables");

function clearPrintBrief() {
  printBriefReceipt.querySelectorAll("dd").forEach((node) => node.remove());
  printBriefTables.replaceChildren();
  printBriefInput.checked = false;
}

function printBriefTable(caption, columns, rows) {
  const table = make("table", "print-brief-table");
  table.appendChild(make("caption", "", caption));
  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  columns.forEach((column) => { const th = make("th", "", column); th.scope = "col"; headRow.appendChild(th); });
  thead.appendChild(headRow);
  const tbody = document.createElement("tbody");
  rows.forEach((row) => {
    const tr = document.createElement("tr");
    row.forEach((cell, index) => {
      const node = document.createElement(index === 0 ? "th" : "td");
      if (index === 0) node.scope = "row";
      fillCell(node, String(cell == null ? "" : cell), index === 0);
      tr.appendChild(node);
    });
    tbody.appendChild(tr);
  });
  table.append(thead, tbody);
  return table;
}

// 一頁摘要的時間主星一行：只有已排出時間主星時才印，只寫輪值，不寫任何日期。
function renderBriefTimelords() {
  printBriefTables.querySelectorAll(".print-brief-timelords").forEach((node) => node.remove());
  const panel = annualPanel();
  const line = panel ? panel.briefLine() : null;
  if (line) printBriefTables.appendChild(make("p", "print-brief-timelords", line));
}

function renderPrintBrief(tree, canonical) {
  clearPrintBrief();
  const Export = window.ChartExport;
  const mode = Export.computationModeLine(canonical.source_response);
  const precision = Export.inputAssumptionEntries(canonical).find((entry) => entry.key === "birth_time_precision");
  [
    `版號（驗算時對照用）：${Export.contractVersionLines(canonical).join(" · ")}`,
    mode ? `${mode.label}: ${mode.value}` : null, precision ? Export.inputAssumptionText(precision) : null,
  ].filter(Boolean).forEach((line) => printBriefReceipt.appendChild(make("dd", "", line)));
  const brief = window.ChartViewModel.printBriefRows(tree);
  if (!brief) { printBriefTables.appendChild(make("p", "note", "這次的位置表無法摘要，見完整列印。")); return; }
  printBriefTables.appendChild(printBriefTable("天體與軸點", brief.columns, brief.rows));
}
