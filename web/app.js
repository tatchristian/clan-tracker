const state = {
  clans: [],
  entries: [],
};

const cardsEl = document.getElementById("cards");
const rosterChipsEl = document.getElementById("rosterChips");
const clearSessionBtn = document.getElementById("clearSessionBtn");
const runCaptureBtn = document.getElementById("runCaptureBtn");
const confirmAllBtn = document.getElementById("confirmAllBtn");
const saveBtn = document.getElementById("saveBtn");
const saveBanner = document.getElementById("saveBanner");
const zoomModal = document.getElementById("zoomModal");
const zoomImg = document.getElementById("zoomImg");

zoomModal.addEventListener("click", () => zoomModal.classList.add("hidden"));

function screenshotUrl(absPath) {
  if (!absPath) return "";
  const normalized = absPath.replace(/\\/g, "/");
  const idx = normalized.lastIndexOf("/captures/");
  if (idx === -1) return "";
  return "/captures/" + encodeURIComponent(normalized.slice(idx + "/captures/".length)).replace(/%2F/g, "/");
}

function formatDelta(val) {
  if (val === null || val === undefined) return "";
  if (val > 0) return `<span class="delta pos">(+${val})</span>`;
  if (val < 0) return `<span class="delta neg">(${val})</span>`;
  return `<span class="delta">(0)</span>`;
}

function isValidEntry(entry) {
  return (
    entry.clan_name.trim() !== "" &&
    entry.clan_tag.trim() !== "" &&
    entry.region.trim() !== "" &&
    entry.glory !== null &&
    entry.glory !== "" &&
    !Number.isNaN(Number(entry.glory)) &&
    entry.captured_at.trim() !== ""
  );
}

function updateSaveButton() {
  const included = state.entries.filter((e) => e.include !== false);
  const allReady = included.length > 0 && included.every((e) => e.confirmed && isValidEntry(e));
  saveBtn.disabled = !allReady;
}

function renderRoster() {
  rosterChipsEl.innerHTML = "";
  for (const clan of state.clans) {
    const chip = document.createElement("span");
    chip.className = "chip";
    const labelSpan = document.createElement("span");
    labelSpan.textContent = `${clan.name} `;
    const tagStrong = document.createElement("strong");
    tagStrong.textContent = `[${clan.tag}]`;
    labelSpan.appendChild(tagStrong);
    chip.appendChild(labelSpan);

    const personalBtn = document.createElement("button");
    personalBtn.type = "button";
    personalBtn.title = "Toggle as your personal Clan Space clan";
    personalBtn.textContent = clan.is_personal ? "★ Personal" : "☆ Personal";
    personalBtn.style.fontSize = "0.75rem";
    personalBtn.style.color = clan.is_personal ? "var(--gold)" : "var(--muted)";
    personalBtn.onclick = async () => {
      await fetch("/api/clans/personal", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tag: clan.tag }),
      });
      await loadState();
    };
    chip.appendChild(personalBtn);

    const btn = document.createElement("button");
    btn.title = "Remove clan";
    btn.textContent = "×";
    btn.onclick = async () => {
      await fetch("/api/clans/remove", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target: clan.tag }),
      });
      await loadState();
    };
    chip.appendChild(btn);
    rosterChipsEl.appendChild(chip);
  }
}

async function handleManualImage(entryIndex, file) {
  const entry = state.entries[entryIndex];
  const reader = new FileReader();
  reader.onload = async () => {
    try {
      const res = await fetch("/api/ocr", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          expected_name: entry.expected_name || entry.clan_name,
          expected_tag: entry.expected_tag || entry.clan_tag,
          image_data_url: reader.result,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        saveBanner.textContent = data.error || `OCR failed (HTTP ${res.status}).`;
        saveBanner.classList.add("error");
        saveBanner.classList.remove("hidden");
        return;
      }
      if (data.entry) {
        state.entries[entryIndex] = { ...data.entry, include: true, confirmed: false };
        renderCards();
      }
    } catch (err) {
      saveBanner.textContent = `OCR upload failed: ${err.message || err}`;
      saveBanner.classList.add("error");
      saveBanner.classList.remove("hidden");
    }
  };
  reader.readAsDataURL(file);
}

function renderCards() {
  cardsEl.innerHTML = "";
  state.entries.forEach((entry, idx) => {
    if (entry.include === undefined) entry.include = true;
    const card = document.createElement("article");
    card.className = "card";

    // Left: Screenshot + Paste/Drop/Upload
    const shotBox = document.createElement("div");
    shotBox.className = "shot-box";
    shotBox.tabIndex = 0;

    const imgUrl = screenshotUrl(entry.screenshot_path);
    if (imgUrl) {
      const img = document.createElement("img");
      img.src = imgUrl;
      img.alt = `${entry.clan_tag} Visit screenshot`;
      img.onclick = () => {
        zoomImg.src = imgUrl;
        zoomModal.classList.remove("hidden");
      };
      shotBox.appendChild(img);
    }

    const hint = document.createElement("div");
    hint.className = "shot-hint";
    hint.textContent = "Click & Ctrl+V to paste, drag-drop, or choose Visit screenshot";
    shotBox.appendChild(hint);

    const fileInput = document.createElement("input");
    fileInput.type = "file";
    fileInput.accept = "image/png,image/jpeg,image/webp";
    fileInput.onchange = (ev) => {
      if (ev.target.files[0]) handleManualImage(idx, ev.target.files[0]);
    };
    shotBox.appendChild(fileInput);

    shotBox.addEventListener("dragover", (e) => {
      e.preventDefault();
      shotBox.classList.add("dragover");
    });
    shotBox.addEventListener("dragleave", () => shotBox.classList.remove("dragover"));
    shotBox.addEventListener("drop", (e) => {
      e.preventDefault();
      shotBox.classList.remove("dragover");
      if (e.dataTransfer.files[0]) handleManualImage(idx, e.dataTransfer.files[0]);
    });
    shotBox.addEventListener("paste", (e) => {
      const item = Array.from(e.clipboardData.items).find((i) => i.type.startsWith("image/"));
      if (item) handleManualImage(idx, item.getAsFile());
    });

    // Right: Editable fields + warnings + confirm
    const right = document.createElement("div");
    const cardHead = document.createElement("div");
    cardHead.className = "card-head";
    const titleEl = document.createElement("strong");
    titleEl.textContent = `${entry.expected_name || entry.clan_name} [${entry.expected_tag || entry.clan_tag}]`;
    if (entry.elapsed_seconds !== undefined) {
      const timeEl = document.createElement("span");
      timeEl.className = "delta";
      timeEl.textContent = `${entry.elapsed_seconds}s`;
      titleEl.appendChild(timeEl);
    }
    const badgeEl = document.createElement("span");
    badgeEl.className = `badge ${entry.needs_review ? "warn" : "ok"}`;
    badgeEl.textContent = entry.needs_review ? "Needs Review" : "OCR Verified";
    cardHead.appendChild(titleEl);
    cardHead.appendChild(badgeEl);
    right.appendChild(cardHead);

    if (entry.warnings && entry.warnings.length > 0) {
      const ul = document.createElement("ul");
      ul.className = "warnings";
      for (const w of entry.warnings) {
        const li = document.createElement("li");
        li.textContent = w;
        ul.appendChild(li);
      }
      right.appendChild(ul);
    }

    const fieldsGrid = document.createElement("div");
    fieldsGrid.className = "fields";

    const fieldDefs = [
      ["clan_name", "Clan Name", "text", ""],
      ["region", "Region", "text", ""],
      ["glory", "Glory Points", "number", formatDelta(entry.glory_delta)],
      ["honor", "Honor (%)", "number", ""],
      ["captured_at", "Captured At (UTC)", "text", ""],
    ];

    for (const [key, label, type, extraHtml] of fieldDefs) {
      const wrap = document.createElement("div");
      wrap.className = "field";
      wrap.innerHTML = `<label>${label}${extraHtml}</label>`;
      const input = document.createElement("input");
      input.type = type;
      input.value = entry[key] ?? "";
      input.oninput = () => {
        entry[key] = type === "number" && input.value !== "" ? Number(input.value) : input.value;
        updateSaveButton();
      };
      wrap.appendChild(input);
      fieldsGrid.appendChild(wrap);
    }
    right.appendChild(fieldsGrid);

    const foot = document.createElement("div");
    foot.className = "card-foot";

    const confirmLbl = document.createElement("label");
    const confirmCb = document.createElement("input");
    confirmCb.type = "checkbox";
    confirmCb.checked = Boolean(entry.confirmed);
    confirmCb.onchange = () => {
      entry.confirmed = confirmCb.checked;
      updateSaveButton();
    };
    confirmLbl.appendChild(confirmCb);
    confirmLbl.append(" Confirm values for snapshot");

    const includeLbl = document.createElement("label");
    const includeCb = document.createElement("input");
    includeCb.type = "checkbox";
    includeCb.checked = entry.include !== false;
    includeCb.onchange = () => {
      entry.include = includeCb.checked;
      updateSaveButton();
    };
    includeLbl.appendChild(includeCb);
    includeLbl.append(" Include clan");

    foot.appendChild(confirmLbl);
    foot.appendChild(includeLbl);
    right.appendChild(foot);

    card.appendChild(shotBox);
    card.appendChild(right);
    cardsEl.appendChild(card);
  });

  updateSaveButton();
}

async function loadState() {
  const res = await fetch("/api/state");
  const data = await res.json();
  state.clans = data.clans || [];
  state.entries = (data.entries || []).map((e) => ({
    ...e,
    include: true,
    confirmed: false,
  }));
  renderRoster();
  renderCards();
}

document.getElementById("addClanForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = document.getElementById("newClanName").value.trim();
  const tag = document.getElementById("newClanTag").value.trim().toUpperCase();
  if (!name || !tag) return;
  await fetch("/api/clans/add", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, tag }),
  });
  document.getElementById("newClanName").value = "";
  document.getElementById("newClanTag").value = "";
  await loadState();
});

clearSessionBtn.addEventListener("click", async () => {
  await fetch("/api/clear", { method: "POST" });
  saveBanner.textContent = "Session cleared.";
  saveBanner.classList.remove("error", "hidden");
  await loadState();
});

confirmAllBtn.addEventListener("click", () => {
  const included = state.entries.filter((e) => e.include !== false);
  const allConfirmed = included.length > 0 && included.every((e) => e.confirmed);
  for (const entry of included) {
    entry.confirmed = !allConfirmed;
  }
  renderCards();
});

runCaptureBtn.addEventListener("click", async () => {
  saveBanner.classList.add("hidden");
  saveBanner.classList.remove("error");
  runCaptureBtn.disabled = true;
  runCaptureBtn.textContent = "Capturing Roblox...";

  const res = await fetch("/api/run", { method: "POST" });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    saveBanner.textContent = err.error || `Failed to start auto-capture (HTTP ${res.status}). Restart UDA Tracker.bat if an older server is still running.`;
    saveBanner.classList.add("error");
    saveBanner.classList.remove("hidden");
    runCaptureBtn.disabled = false;
    runCaptureBtn.textContent = "Run Auto-Capture";
    return;
  }

  saveBanner.textContent = "Auto-capture running — do not touch mouse or keyboard until complete.";
  saveBanner.classList.remove("hidden");

  const poll = setInterval(async () => {
    try {
      const sRes = await fetch("/api/run/status");
      if (!sRes.ok) throw new Error(`HTTP ${sRes.status}`);
      const status = await sRes.json();
      if (!status.running) {
        clearInterval(poll);
        runCaptureBtn.disabled = false;
        runCaptureBtn.textContent = "Run Auto-Capture";
        if (status.status === "error") {
          saveBanner.textContent = `Auto-capture failed: ${status.error}`;
          saveBanner.classList.add("error");
        } else {
          saveBanner.textContent = "Auto-capture complete! Review and confirm each clan below.";
          await loadState();
        }
        saveBanner.classList.remove("hidden");
      }
    } catch (err) {
      clearInterval(poll);
      runCaptureBtn.disabled = false;
      runCaptureBtn.textContent = "Run Auto-Capture";
      saveBanner.textContent = `Lost connection while checking auto-capture status: ${err.message || err}`;
      saveBanner.classList.add("error");
      saveBanner.classList.remove("hidden");
    }
  }, 1500);
});

saveBtn.addEventListener("click", async () => {
  saveBanner.classList.add("hidden");
  saveBanner.classList.remove("error");
  const included = state.entries.filter((e) => e.include !== false);
  const res = await fetch("/api/snapshot", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ entries: included }),
  });
  const data = await res.json();
  if (!res.ok) {
    saveBanner.textContent = data.error || "Failed to save snapshot.";
    saveBanner.classList.add("error");
    saveBanner.classList.remove("hidden");
    return;
  }
  saveBanner.textContent = `Saved! Send ${data.paths.latest_path} (or ${data.paths.csv_path}) to your friend.`;
  saveBanner.classList.remove("hidden");
});

loadState();
