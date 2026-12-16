const form = document.getElementById("summaryForm");
const dropZone = document.getElementById("dropZone");
const fileInput = document.getElementById("fileInput");
const fileBadge = document.getElementById("fileBadge");
const fileNameEl = document.getElementById("fileName");
const fileSizeEl = document.getElementById("fileSize");
const removeFileBtn = document.getElementById("removeFileBtn");
const textInput = document.getElementById("textInput");
const charCountEl = document.getElementById("charCount");
const modelSelect = document.getElementById("modelSelect");
const clearBtn = document.getElementById("clearBtn");
const summarizeBtn = document.getElementById("summarizeBtn");
const summarizeLabel = document.getElementById("summarizeLabel");
const btnSpinner = summarizeBtn.querySelector(".btn-spinner");
const emptyState = document.getElementById("emptyState");
const loadingState = document.getElementById("loadingState");
const summaryOutput = document.getElementById("summaryOutput");
const errorBanner = document.getElementById("errorBanner");
const apiWarning = document.getElementById("apiWarning");
const copyBtn = document.getElementById("copyBtn");
const resultMeta = document.getElementById("resultMeta");

let selectedFile = null;
let lastSummaryRaw = "";

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function updateInputState() {
  const len = textInput.value.length;
  charCountEl.textContent = `${len.toLocaleString()} chars`;
  summarizeBtn.disabled = len === 0 && !selectedFile;
}

function setSelectedFile(file) {
  selectedFile = file || null;
  if (selectedFile) {
    fileNameEl.textContent = selectedFile.name;
    fileSizeEl.textContent = formatBytes(selectedFile.size);
    fileBadge.classList.remove("hidden");
  } else {
    fileInput.value = "";
    fileBadge.classList.add("hidden");
  }
  updateInputState();
}

function setLoading(isLoading) {
  summarizeBtn.disabled = isLoading || (textInput.value.trim().length === 0 && !selectedFile);
  clearBtn.disabled = isLoading;
  btnSpinner.classList.toggle("hidden", !isLoading);
  summarizeLabel.textContent = isLoading ? "Summarizing..." : "Summarize";

  if (isLoading) {
    errorBanner.classList.add("hidden");
    emptyState.classList.add("hidden");
    summaryOutput.classList.add("hidden");
    loadingState.classList.remove("hidden");
    copyBtn.classList.add("hidden");
    resultMeta.classList.add("hidden");
  } else {
    loadingState.classList.add("hidden");
  }
}

function showError(message) {
  errorBanner.textContent = message;
  errorBanner.classList.remove("hidden");
  summaryOutput.classList.add("hidden");
  if (!lastSummaryRaw) {
    emptyState.classList.remove("hidden");
  }
}

function appendFormattedInline(parent, text) {
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let lastIndex = 0;
  let match;

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      parent.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
    }
    const token = match[0];
    if (token.startsWith("**") && token.endsWith("**")) {
      const strong = document.createElement("strong");
      strong.textContent = token.slice(2, -2);
      parent.appendChild(strong);
    } else if (token.startsWith("`") && token.endsWith("`")) {
      const code = document.createElement("code");
      code.textContent = token.slice(1, -1);
      parent.appendChild(code);
    }
    lastIndex = pattern.lastIndex;
  }

  if (lastIndex < text.length) {
    parent.appendChild(document.createTextNode(text.slice(lastIndex)));
  }
}

function renderSummary(markdown) {
  summaryOutput.innerHTML = "";
  const lines = markdown.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  let listEl = null;

  for (const line of lines) {
    const bulletMatch = line.match(/^[-*•]\s+(.*)$/);
    if (bulletMatch) {
      if (!listEl) {
        listEl = document.createElement("ul");
        summaryOutput.appendChild(listEl);
      }
      const li = document.createElement("li");
      appendFormattedInline(li, bulletMatch[1]);
      listEl.appendChild(li);
    } else {
      listEl = null;
      const p = document.createElement("p");
      appendFormattedInline(p, line);
      summaryOutput.appendChild(p);
    }
  }

  emptyState.classList.add("hidden");
  errorBanner.classList.add("hidden");
  summaryOutput.classList.remove("hidden");
  copyBtn.classList.remove("hidden");
}

async function handleSummarize(event) {
  event.preventDefault();
  const text = textInput.value.trim();
  if (!text && !selectedFile) {
    showError("Please paste text or upload a document first.");
    return;
  }

  lastSummaryRaw = "";
  setLoading(true);

  try {
    const formData = new FormData();
    formData.append("model", modelSelect.value);
    if (text) {
      formData.append("text", text);
    }
    if (selectedFile) {
      formData.append("file", selectedFile);
    }

    const response = await fetch("/api/summarize", {
      method: "POST",
      body: formData,
    });
    const data = await response.json();

    if (!response.ok) {
      throw new Error(data.error || `Request failed (${response.status})`);
    }

    lastSummaryRaw = data.summary || "";
    renderSummary(lastSummaryRaw);

    const metaParts = [data.model || modelSelect.value];
    if (typeof data.latencyMs === "number") {
      metaParts.push(`${(data.latencyMs / 1000).toFixed(2)}s`);
    }
    if (data.usage && data.usage.totalTokens) {
      metaParts.push(`${data.usage.totalTokens} tokens`);
    }
    resultMeta.textContent = metaParts.join(" · ");
    resultMeta.classList.remove("hidden");
  } catch (err) {
    showError(err.message || "Could not summarize content.");
  } finally {
    setLoading(false);
  }
}

dropZone.addEventListener("click", () => fileInput.click());
dropZone.addEventListener("keydown", (e) => {
  if (e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    fileInput.click();
  }
});

dropZone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropZone.classList.add("drag-over");
});

dropZone.addEventListener("dragleave", () => {
  dropZone.classList.remove("drag-over");
});

dropZone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropZone.classList.remove("drag-over");
  const file = e.dataTransfer?.files?.[0];
  if (file) {
    setSelectedFile(file);
  }
});

fileInput.addEventListener("change", () => {
  const file = fileInput.files?.[0];
  setSelectedFile(file || null);
});

removeFileBtn.addEventListener("click", () => {
  setSelectedFile(null);
});

textInput.addEventListener("input", updateInputState);
textInput.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && !summarizeBtn.disabled) {
    form.requestSubmit();
  }
});

clearBtn.addEventListener("click", () => {
  textInput.value = "";
  setSelectedFile(null);
  lastSummaryRaw = "";
  summaryOutput.innerHTML = "";
  summaryOutput.classList.add("hidden");
  errorBanner.classList.add("hidden");
  copyBtn.classList.add("hidden");
  resultMeta.classList.add("hidden");
  emptyState.classList.remove("hidden");
  updateInputState();
});

copyBtn.addEventListener("click", async () => {
  if (!lastSummaryRaw) return;
  try {
    await navigator.clipboard.writeText(lastSummaryRaw);
    copyBtn.textContent = "Copied";
    setTimeout(() => {
      copyBtn.textContent = "Copy";
    }, 1500);
  } catch {
    copyBtn.textContent = "Copy failed";
  }
});

form.addEventListener("submit", handleSummarize);

async function checkHealth() {
  try {
    const res = await fetch("/api/health");
    if (!res.ok) return;
    const data = await res.json();
    if (!data.hasApiKey) {
      apiWarning.classList.remove("hidden");
    }
    if (Array.isArray(data.models) && data.models.length > 0) {
      modelSelect.innerHTML = "";
      for (const m of data.models) {
        const opt = document.createElement("option");
        opt.value = m.id;
        opt.textContent = m.label;
        if (m.id === data.defaultModel) {
          opt.selected = true;
        }
        modelSelect.appendChild(opt);
      }
    }
  } catch {
    // Ignore transient startup checks
  }
}

updateInputState();
checkHealth();
