/* md.paste — Frontend SPA: Editor, Directory Browser, Sequential Reader, Auth & GSAP */

const state = {
  user: null,
  allowSignups: true,
  maxPasteBytes: 524288,
  siteTitle: "md.paste",
  editorMode: "split", // 'edit' | 'split' | 'preview'
  currentView: null,
  currentReaderData: null,
  tocObserver: null,
  previewTimer: null,
};

const SAMPLE_MARKDOWN = `# Welcome to md.paste

A minimal Markdown pastebin & sequential directory notebook styled in **Rosé Pine** with cyan & teal accents.

## What you can do

- **Instant anonymous pastes** — paste, pick an expiry, and share a short \`/p/<id>\` link
- **Directory notes** — sign up to organize files like \`/username/notes/0021.md\`, \`0022.md\` and read them in order
- **Batch upload** — drag & drop multiple \`.md\` files straight into any folder
- **Full rendering** — GFM tables, task lists, syntax-highlighted code, KaTeX math, and Mermaid diagrams

### Code & Math Example

\`\`\`python
def next_note(files: list[str], current: str) -> str | None:
    ordered = sorted(files)
    idx = ordered.index(current)
    return ordered[idx + 1] if idx + 1 < len(ordered) else None
\`\`\`

Inline math like $E = mc^2$ and display blocks work out of the box:

$$
\\sum_{i=1}^{n} i = \\frac{n(n+1)}{2}
$$

### Diagram Example

\`\`\`mermaid
flowchart LR
  Write[Write or Drop .md] --> Save[Save to /user/folder/0021.md]
  Save --> Read[Read with Prev / Next]
\`\`\`
`;

// ── DOM & Utility Helpers ───────────────────────────────────────────────────

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function formatDate(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  return d.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

function formatRelative(ts) {
  if (!ts) return "";
  const diff = Math.floor(Date.now() / 1000) - ts;
  if (diff < 60) return "just now";
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  if (diff < 604800) return `${Math.floor(diff / 86400)}d ago`;
  return formatDate(ts);
}

function showToast(message, isError = false) {
  const region = $("#toast-region");
  if (!region) return;
  const el = document.createElement("div");
  el.className = `toast${isError ? " error" : ""}`;
  el.textContent = message;
  region.appendChild(el);
  if (window.gsap && document.documentElement.classList.contains("motion")) {
    window.gsap.fromTo(
      el,
      { y: 12, opacity: 0 },
      { y: 0, opacity: 1, duration: 0.22, ease: "power2.out" }
    );
  }
  setTimeout(() => {
    if (window.gsap && document.documentElement.classList.contains("motion")) {
      window.gsap.to(el, {
        y: 8,
        opacity: 0,
        duration: 0.18,
        onComplete: () => el.remove(),
      });
    } else {
      el.remove();
    }
  }, 3200);
}

async function copyText(text, label = "Copied to clipboard") {
  try {
    await navigator.clipboard.writeText(text);
    showToast(label);
  } catch {
    showToast("Clipboard permission denied", true);
  }
}

async function api(url, options = {}) {
  const res = await fetch(url, {
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    ...options,
  });
  let payload = {};
  const text = await res.text();
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = { error: text };
    }
  }
  if (!res.ok) {
    const err = new Error(payload.error || `Request failed (${res.status})`);
    err.status = res.status;
    throw err;
  }
  return payload;
}

function animateEntrance(selector) {
  if (!window.gsap || !document.documentElement.classList.contains("motion")) return;
  const targets = $$(selector);
  if (!targets.length) return;
  window.gsap.fromTo(
    targets,
    { y: 10, opacity: 0 },
    {
      y: 0,
      opacity: 1,
      duration: 0.34,
      stagger: 0.03,
      ease: "power2.out",
      clearProps: "transform,opacity",
    }
  );
}

// ── Theme Toggle (palash.pro circular view transition) ───────────────────────

function getCurrentTheme() {
  return document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
}

function applyTheme(nextTheme) {
  document.documentElement.setAttribute("data-theme", nextTheme);
  document.documentElement.style.colorScheme = nextTheme;
  localStorage.setItem("mdpaste_theme", nextTheme);
  const meta = $('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", nextTheme === "light" ? "#faf4ed" : "#191724");
  reRenderMermaidOnThemeChange();
}

function toggleTheme() {
  const next = getCurrentTheme() === "light" ? "dark" : "light";
  const btn = $("#theme-toggle");
  const rect = btn ? btn.getBoundingClientRect() : null;
  const x = rect && rect.width > 0 ? rect.left + rect.width / 2 : window.innerWidth - 48;
  const y = rect && rect.height > 0 ? rect.top + rect.height / 2 : 32;
  const motion = document.documentElement.classList.contains("motion");

  if (!motion || typeof document.startViewTransition !== "function") {
    applyTheme(next);
    return;
  }

  const radius = Math.hypot(
    Math.max(x, window.innerWidth - x),
    Math.max(y, window.innerHeight - y)
  );
  document.documentElement.classList.add("is-theme-switching");
  let transition;
  try {
    transition = document.startViewTransition(() => applyTheme(next));
  } catch {
    document.documentElement.classList.remove("is-theme-switching");
    applyTheme(next);
    return;
  }

  transition.ready
    .then(() => {
      document.documentElement.animate(
        {
          clipPath: [
            `circle(0px at ${x}px ${y}px)`,
            `circle(${radius}px at ${x}px ${y}px)`,
          ],
        },
        {
          duration: 520,
          easing: "cubic-bezier(0.22, 1, 0.36, 1)",
          pseudoElement: "::view-transition-new(root)",
        }
      );
    })
    .catch(() => {})
    .finally(() => {
      transition.finished.finally(() => {
        document.documentElement.classList.remove("is-theme-switching");
      });
    });
}

// ── Markdown + KaTeX + Highlight.js + Mermaid Pipeline ─────────────────────

function renderMarkdownWithMath(rawMd) {
  const codePlaceholders = [];
  const mathPlaceholders = [];

  // 1. Protect fenced code blocks & inline code from math regexes.
  let text = String(rawMd || "");
  text = text.replace(/```[\s\S]*?```|~~~[\s\S]*?~~~/g, (match) => {
    const idx = codePlaceholders.length;
    codePlaceholders.push(match);
    return `\u0000CODEBLOCK_${idx}\u0000`;
  });
  text = text.replace(/`[^`\n]+`/g, (match) => {
    const idx = codePlaceholders.length;
    codePlaceholders.push(match);
    return `\u0000CODEBLOCK_${idx}\u0000`;
  });

  // 2. Extract display $$...$$ and inline $...$ math.
  text = text.replace(/\$\$([\s\S]+?)\$\$/g, (_, expr) => {
    const idx = mathPlaceholders.length;
    mathPlaceholders.push({ expr: expr.trim(), display: true });
    return `\u0000MATH_${idx}\u0000`;
  });
  text = text.replace(/(^|[^\\$])\$([^\n$]+?)\$/g, (full, prefix, expr) => {
    if (!expr.trim()) return full;
    const idx = mathPlaceholders.length;
    mathPlaceholders.push({ expr: expr.trim(), display: false });
    return `${prefix}\u0000MATH_${idx}\u0000`;
  });

  // 3. Restore code placeholders before marked parses Markdown.
  text = text.replace(/\u0000CODEBLOCK_(\d+)\u0000/g, (_, idx) => codePlaceholders[Number(idx)]);

  let html = "";
  if (window.marked) {
    window.marked.setOptions({ gfm: true, breaks: false });
    html = window.marked.parse(text);
  } else {
    html = `<pre>${escapeHtml(text)}</pre>`;
  }

  // 4. Sanitize HTML before injecting rendered KaTeX markup.
  if (window.DOMPurify) {
    html = window.DOMPurify.sanitize(html, { USE_PROFILES: { html: true } });
  }

  // 5. Render KaTeX into math placeholders.
  html = html.replace(/\u0000MATH_(\d+)\u0000/g, (_, idx) => {
    const item = mathPlaceholders[Number(idx)];
    if (!item) return "";
    if (window.katex) {
      try {
        return window.katex.renderToString(item.expr, {
          displayMode: item.display,
          throwOnError: false,
        });
      } catch {
        return `<code>${escapeHtml(item.expr)}</code>`;
      }
    }
    return `<code>${escapeHtml(item.expr)}</code>`;
  });

  return html;
}

function hydrateMarkdownContainer(container) {
  if (!container) return [];
  const headings = [];
  const usedIds = new Set();

  // Heading anchors & TOC extraction
  $$("h1, h2, h3", container).forEach((h) => {
    const label = h.textContent.trim();
    if (!label) return;
    let baseId = label
      .toLowerCase()
      .replace(/[^a-z0-9\s-]/g, "")
      .trim()
      .replace(/\s+/g, "-") || "section";
    let id = baseId;
    let n = 2;
    while (usedIds.has(id)) {
      id = `${baseId}-${n++}`;
    }
    usedIds.add(id);
    h.id = id;
    headings.push({ id, label, level: Number(h.tagName.slice(1)) });
  });

  // Code blocks: highlight + Mermaid extraction + Copy header
  $$("pre", container).forEach((pre) => {
    const code = $("code", pre);
    if (!code) return;
    const cls = code.className || "";
    const langMatch = cls.match(/language-([a-z0-9_+-]+)/i);
    const lang = langMatch ? langMatch[1].toLowerCase() : "";

    if (lang === "mermaid") {
      const wrap = document.createElement("div");
      wrap.className = "mermaid-wrap";
      const diagram = document.createElement("div");
      diagram.className = "mermaid";
      diagram.dataset.source = code.textContent;
      diagram.textContent = code.textContent;
      wrap.appendChild(diagram);
      pre.replaceWith(wrap);
      return;
    }

    if (window.hljs) {
      try {
        window.hljs.highlightElement(code);
      } catch {
        // Fallback to plain monospace
      }
    }

    const rawCode = code.textContent || "";
    const wrap = document.createElement("div");
    wrap.className = "code-block-wrap";
    const head = document.createElement("div");
    head.className = "code-block-head";
    const langSpan = document.createElement("span");
    langSpan.textContent = lang || "text";
    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "chip-btn";
    copyBtn.textContent = "Copy";
    copyBtn.addEventListener("click", () => {
      copyText(rawCode, "Code copied");
      copyBtn.textContent = "Copied";
      setTimeout(() => {
        copyBtn.textContent = "Copy";
      }, 1500);
    });
    head.append(langSpan, copyBtn);
    pre.parentNode.insertBefore(wrap, pre);
    wrap.append(head, pre);
  });

  // External links open safely in a new tab
  $$("a[href^='http']", container).forEach((a) => {
    a.target = "_blank";
    a.rel = "noopener noreferrer";
  });

  runMermaid(container);
  return headings;
}

function configureMermaid() {
  if (!window.mermaid) return;
  const dark = getCurrentTheme() === "dark";
  window.mermaid.initialize({
    startOnLoad: false,
    securityLevel: "strict",
    theme: "base",
    themeVariables: dark
      ? {
          darkMode: true,
          background: "#14121f",
          primaryColor: "#26233a",
          primaryTextColor: "#e0def4",
          primaryBorderColor: "#56e2ec",
          lineColor: "#56e2ec",
          secondaryColor: "#1f1d2e",
          tertiaryColor: "#312e45",
          fontFamily: "Geist, sans-serif",
        }
      : {
          darkMode: false,
          background: "#fffaf3",
          primaryColor: "#f2e9e1",
          primaryTextColor: "#443f63",
          primaryBorderColor: "#0b7a94",
          lineColor: "#0b7a94",
          secondaryColor: "#faf4ed",
          tertiaryColor: "#dfd6cd",
          fontFamily: "Geist, sans-serif",
        },
  });
}

async function runMermaid(container) {
  if (!window.mermaid) return;
  const nodes = $$(".mermaid", container);
  if (!nodes.length) return;
  configureMermaid();
  try {
    await window.mermaid.run({ nodes });
  } catch {
    // Ignore syntax errors while user is typing live in editor
  }
}

function reRenderMermaidOnThemeChange() {
  const nodes = $$(".mermaid");
  if (!nodes.length) return;
  nodes.forEach((node) => {
    if (node.dataset.source) {
      node.removeAttribute("data-processed");
      node.textContent = node.dataset.source;
    }
  });
  runMermaid(document);
}

// ── Navigation & Router ─────────────────────────────────────────────────────

function updateNavBar(contextLabel = "pastebin", activeKey = "") {
  const ctx = $("#nav-context");
  if (ctx) ctx.textContent = contextLabel;
  $$(".nav-link[data-nav-key]").forEach((el) => {
    el.classList.toggle("active", el.dataset.navKey === activeKey);
  });

  const slot = $("#nav-auth-slot");
  if (!slot) return;
  if (state.user) {
    slot.innerHTML = `
      <a href="/${escapeHtml(state.user.username)}" class="nav-link${activeKey === "me" ? " active" : ""}" data-link>@${escapeHtml(state.user.username)}</a>
      <a href="/settings" class="nav-link${activeKey === "settings" ? " active" : ""}" data-link>Settings</a>
    `;
  } else {
    slot.innerHTML = `
      <a href="/login" class="nav-link${activeKey === "login" ? " active" : ""}" data-link>Log in</a>
      ${state.allowSignups ? `<a href="/signup" class="btn btn-sm btn-primary" data-link>Sign up</a>` : ""}
    `;
  }
}

function navigate(url, replace = false) {
  if (replace) {
    history.replaceState({}, "", url);
  } else {
    history.pushState({}, "", url);
  }
  route();
}

async function refreshSession() {
  try {
    const data = await api("/api/auth/me");
    state.user = data.user || null;
    state.allowSignups = Boolean(data.allow_signups);
    state.maxPasteBytes = data.max_paste_bytes || 524288;
    state.siteTitle = data.site_title || "md.paste";
  } catch {
    state.user = null;
  }
}

// ── Views: Editor ───────────────────────────────────────────────────────────

function renderEditorView(prefill = null) {
  state.currentView = "editor";
  state.currentReaderData = null;
  updateNavBar("editor", "new");

  const draft = prefill || loadDraft();
  const initialDest = draft.dest || (state.user ? "directory" : "paste");
  const isEditingExisting = Boolean(draft.editingExisting);

  const appEl = $("#app");
  appEl.innerHTML = `
    <div class="wrap editor-shell" id="editor-dropzone">
      <div class="editor-topbar anim-in">
        <div class="editor-meta-group">
          <input id="ed-title" class="field-input editor-title-input" type="text"
            placeholder="Title (optional — auto-detected from # Heading)"
            value="${escapeHtml(draft.title || "")}" />
          <div class="segmented" role="group" aria-label="Editor view mode">
            <button type="button" data-mode="edit" class="${state.editorMode === "edit" ? "active" : ""}">Edit</button>
            <button type="button" data-mode="split" class="${state.editorMode === "split" ? "active" : ""}">Split</button>
            <button type="button" data-mode="preview" class="${state.editorMode === "preview" ? "active" : ""}">Preview</button>
          </div>
        </div>
        <div class="reader-actions">
          <label class="btn btn-sm" style="cursor:pointer;">
            Upload .md
            <input id="ed-file-input" type="file" accept=".md,.markdown,.txt,text/markdown,text/plain" multiple hidden />
          </label>
          <button type="button" class="btn btn-sm" id="ed-clear-btn">Clear</button>
          <button type="button" class="btn btn-primary" id="ed-publish-btn">
            ${isEditingExisting ? "Update Note" : initialDest === "directory" ? "Save Note" : "Publish Paste"}
          </button>
        </div>
      </div>

      <div class="editor-dest-bar anim-in">
        <div class="segmented" role="group" aria-label="Destination type">
          <button type="button" id="dest-paste-btn" class="${initialDest === "paste" ? "active" : ""}">Quick Paste (/p/id)</button>
          <button type="button" id="dest-dir-btn" class="${initialDest === "directory" ? "active" : ""}">Directory (/user/path)</button>
        </div>

        <div id="dest-paste-fields" class="dest-fields" style="${initialDest === "paste" ? "" : "display:none;"}">
          <span class="muted" style="font-size:0.84rem;">Expires:</span>
          <select id="ed-expiry" class="field-select">
            <option value="never" ${draft.expiry === "never" ? "selected" : ""}>Never</option>
            <option value="1h" ${draft.expiry === "1h" ? "selected" : ""}>1 hour</option>
            <option value="1d" ${draft.expiry === "1d" ? "selected" : ""}>1 day</option>
            <option value="7d" ${draft.expiry === "7d" ? "selected" : ""}>7 days</option>
            <option value="30d" ${draft.expiry === "30d" ? "selected" : ""}>30 days</option>
          </select>
          <span class="muted mono" style="font-size:0.78rem;">No account required</span>
        </div>

        <div id="dest-dir-fields" class="dest-fields" style="${initialDest === "directory" ? "" : "display:none;"}">
          ${
            state.user
              ? `
            <span class="dest-prefix">/${escapeHtml(state.user.username)}/</span>
            <input id="ed-folder" class="field-input mono" style="width:160px;" type="text"
              placeholder="folder (optional)" value="${escapeHtml(draft.folder || "")}" />
            <span class="dest-prefix">/</span>
            <input id="ed-slug" class="field-input mono" style="width:170px;" type="text"
              placeholder="0021.md" value="${escapeHtml(draft.slug || "")}" />
            <select id="ed-visibility" class="field-select">
              <option value="public" ${draft.visibility === "public" ? "selected" : ""}>Public</option>
              <option value="unlisted" ${draft.visibility === "unlisted" ? "selected" : ""}>Unlisted</option>
              <option value="private" ${draft.visibility === "private" ? "selected" : ""}>Private</option>
            </select>
          `
              : `
            <span class="muted" style="font-size:0.85rem;">
              <a href="/login" data-link style="color:var(--cyan);">Log in</a> or
              <a href="/signup" data-link style="color:var(--cyan);">sign up</a> to save notes under <code>/username/folder/0021.md</code>.
            </span>
          `
          }
        </div>
      </div>

      <div class="editor-stage-wrap anim-in">
        <div class="editor-toolbar">
          <div class="toolbar-actions">
            <button type="button" class="tool-btn" data-insert="# ">H1</button>
            <button type="button" class="tool-btn" data-insert="## ">H2</button>
            <button type="button" class="tool-btn" data-wrap="**">Bold</button>
            <button type="button" class="tool-btn" data-wrap="*">Italic</button>
            <button type="button" class="tool-btn" data-wrap="\`">Code</button>
            <button type="button" class="tool-btn" data-insert="\n\`\`\`python\n\n\`\`\`\n">Block</button>
            <button type="button" class="tool-btn" data-insert="[text](https://)">Link</button>
            <button type="button" class="tool-btn" data-insert="- [ ] ">Task</button>
            <button type="button" class="tool-btn" data-insert="\n| Col A | Col B |\n| --- | --- |\n| 1 | 2 |\n">Table</button>
            <button type="button" class="tool-btn" data-insert="\n$$\n\n$$\n">Math</button>
            <button type="button" class="tool-btn" data-insert="\n\`\`\`mermaid\nflowchart LR\n  A --> B\n\`\`\`\n">Mermaid</button>
          </div>
          <span class="mono muted" id="ed-stats" style="font-size:0.75rem;">0 B · 0 words</span>
        </div>

        <div class="editor-panes mode-${state.editorMode}" id="ed-panes">
          <div class="write-pane">
            <textarea id="ed-content" class="editor-textarea" spellcheck="false"
              placeholder="Write or paste Markdown here, or drag & drop .md files...">${escapeHtml(draft.content ?? SAMPLE_MARKDOWN)}</textarea>
          </div>
          <div class="preview-pane">
            <article id="ed-preview" class="markdown-body"></article>
          </div>
        </div>
      </div>
    </div>
  `;

  let currentDest = initialDest;
  const textarea = $("#ed-content");
  const preview = $("#ed-preview");
  const panes = $("#ed-panes");
  const stats = $("#ed-stats");
  const publishBtn = $("#ed-publish-btn");

  function syncPreview() {
    const val = textarea.value;
    const bytes = new TextEncoder().encode(val).length;
    const words = val.trim() ? val.trim().split(/\s+/).length : 0;
    stats.textContent = `${formatBytes(bytes)} / ${formatBytes(state.maxPasteBytes)} · ${words} words`;
    preview.innerHTML = renderMarkdownWithMath(val);
    hydrateMarkdownContainer(preview);
    saveDraft();
  }

  function saveDraft() {
    if (isEditingExisting) return;
    localStorage.setItem(
      "mdpaste_draft",
      JSON.stringify({
        title: $("#ed-title")?.value || "",
        content: textarea.value,
        dest: currentDest,
        folder: $("#ed-folder")?.value || "",
        slug: $("#ed-slug")?.value || "",
        visibility: $("#ed-visibility")?.value || "public",
      })
    );
  }

  function setMode(mode) {
    state.editorMode = mode;
    panes.className = `editor-panes mode-${mode}`;
    $$(".editor-topbar .segmented button").forEach((b) =>
      b.classList.toggle("active", b.dataset.mode === mode)
    );
    if (mode !== "edit") syncPreview();
  }

  function setDest(dest) {
    currentDest = dest;
    $("#dest-paste-btn").classList.toggle("active", dest === "paste");
    $("#dest-dir-btn").classList.toggle("active", dest === "directory");
    $("#dest-paste-fields").style.display = dest === "paste" ? "" : "none";
    $("#dest-dir-fields").style.display = dest === "directory" ? "" : "none";
    publishBtn.textContent = isEditingExisting
      ? "Update Note"
      : dest === "directory"
        ? "Save Note"
        : "Publish Paste";
    saveDraft();
  }

  $$(".editor-topbar .segmented button").forEach((b) =>
    b.addEventListener("click", () => setMode(b.dataset.mode))
  );
  $("#dest-paste-btn").addEventListener("click", () => setDest("paste"));
  $("#dest-dir-btn").addEventListener("click", () => setDest("directory"));

  textarea.addEventListener("input", () => {
    clearTimeout(state.previewTimer);
    state.previewTimer = setTimeout(syncPreview, 140);
  });
  $("#ed-title").addEventListener("input", saveDraft);
  if ($("#ed-folder")) $("#ed-folder").addEventListener("input", saveDraft);
  if ($("#ed-slug")) $("#ed-slug").addEventListener("input", saveDraft);

  // Tab indentation & Ctrl/Cmd+Enter publish
  textarea.addEventListener("keydown", (e) => {
    if (e.key === "Tab") {
      e.preventDefault();
      const start = textarea.selectionStart;
      const end = textarea.selectionEnd;
      textarea.value =
        textarea.value.slice(0, start) + "  " + textarea.value.slice(end);
      textarea.selectionStart = textarea.selectionEnd = start + 2;
      syncPreview();
    } else if ((e.ctrlKey || e.metaKey) && (e.key === "Enter" || e.key.toLowerCase() === "s")) {
      e.preventDefault();
      publishBtn.click();
    }
  });

  // Markdown formatting toolbar
  $$(".tool-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const start = textarea.selectionStart;
      const end = textarea.selectionEnd;
      const selected = textarea.value.slice(start, end);
      let replacement = "";
      let cursorOffset = 0;
      if (btn.dataset.wrap) {
        const w = btn.dataset.wrap;
        replacement = `${w}${selected || "text"}${w}`;
        cursorOffset = start + replacement.length;
      } else {
        replacement = btn.dataset.insert || "";
        cursorOffset = start + replacement.length;
      }
      textarea.value =
        textarea.value.slice(0, start) + replacement + textarea.value.slice(end);
      textarea.focus();
      textarea.selectionStart = textarea.selectionEnd = cursorOffset;
      syncPreview();
    });
  });

  $("#ed-clear-btn").addEventListener("click", () => {
    $("#ed-title").value = "";
    textarea.value = "";
    if ($("#ed-slug")) $("#ed-slug").value = "";
    localStorage.removeItem("mdpaste_draft");
    syncPreview();
    textarea.focus();
  });

  // File upload / multi-file batch drop
  async function handlePickedFiles(fileList) {
    const files = Array.from(fileList || []).filter((f) =>
      /\.(md|markdown|txt)$/i.test(f.name) || f.type.startsWith("text/")
    );
    if (!files.length) {
      showToast("Please choose .md or text files.", true);
      return;
    }
    if (files.length === 1) {
      const content = await files[0].text();
      textarea.value = content;
      if ($("#ed-slug") && !$("#ed-slug").value.trim()) {
        $("#ed-slug").value = files[0].name;
      }
      syncPreview();
      showToast(`Loaded ${files[0].name}`);
      return;
    }
    if (!state.user) {
      showToast("Log in to batch-upload multiple .md files to your directory.", true);
      return;
    }
    const folder = ($("#ed-folder")?.value || "").trim();
    const visibility = $("#ed-visibility")?.value || "public";
    const payloadFiles = await Promise.all(
      files.map(async (f) => ({ filename: f.name, content: await f.text() }))
    );
    try {
      const res = await api("/api/notes/batch", {
        method: "POST",
        body: JSON.stringify({ folder_path: folder, visibility, files: payloadFiles }),
      });
      showToast(`Uploaded ${res.count} files`);
      navigate(res.folder_url);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  $("#ed-file-input").addEventListener("change", (e) => {
    handlePickedFiles(e.target.files);
    e.target.value = "";
  });

  const dropzone = $("#editor-dropzone");
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
  });
  dropzone.addEventListener("drop", (e) => {
    if (e.dataTransfer?.files?.length) {
      e.preventDefault();
      handlePickedFiles(e.dataTransfer.files);
    }
  });

  publishBtn.addEventListener("click", async () => {
    const content = textarea.value;
    const title = $("#ed-title").value.trim();
    if (!content.trim()) {
      showToast("Content cannot be empty.", true);
      return;
    }

    publishBtn.disabled = true;
    try {
      if (currentDest === "paste") {
        const expiry = $("#ed-expiry").value;
        const created = await api("/api/pastes", {
          method: "POST",
          body: JSON.stringify({ content, title, expiry }),
        });
        localStorage.setItem(`mdpaste_del_${created.short_id}`, created.delete_token);
        sessionStorage.setItem("mdpaste_new_paste_token", created.delete_token);
        localStorage.removeItem("mdpaste_draft");
        showToast("Paste published");
        navigate(created.url);
      } else {
        if (!state.user) {
          showToast("Please log in to save to a user directory.", true);
          navigate("/login");
          return;
        }
        const folder = ($("#ed-folder")?.value || "").trim().replace(/^\/+|\/+$/g, "");
        let slug = ($("#ed-slug")?.value || "").trim().replace(/^\/+|\/+$/g, "");
        if (!slug) {
          showToast("Enter a filename like 0021.md or my-note", true);
          $("#ed-slug")?.focus();
          return;
        }
        const visibility = $("#ed-visibility")?.value || "public";
        const notePath = folder ? `${folder}/${slug}` : slug;
        const saved = await api(`/api/note/${state.user.username}/${encodeURI(notePath)}`, {
          method: "PUT",
          body: JSON.stringify({ content, title, visibility }),
        });
        localStorage.removeItem("mdpaste_draft");
        showToast(saved.created ? "Note saved" : "Note updated");
        navigate(saved.url);
      }
    } catch (err) {
      showToast(err.message, true);
    } finally {
      publishBtn.disabled = false;
    }
  });

  syncPreview();
  animateEntrance(".anim-in");
}

function loadDraft() {
  try {
    const raw = localStorage.getItem("mdpaste_draft");
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}

// ── Views: Reader (Anonymous Paste & User Note) ─────────────────────────────

function renderReaderView({ kind, data }) {
  state.currentView = "reader";
  state.currentReaderData = { kind, data };

  const isNote = kind === "note";
  const username = isNote ? data.username : null;
  const activeKey = isNote && state.user && state.user.username === username ? "me" : "";
  updateNavBar(isNote ? `@${username}` : `paste/${data.short_id}`, activeKey);

  // Build breadcrumbs
  let crumbsHtml = `<a href="/" data-link>md.paste</a>`;
  if (isNote) {
    crumbsHtml += ` <span>/</span> <a href="/${escapeHtml(username)}" data-link>${escapeHtml(username)}</a>`;
    if (data.folder_path) {
      const segs = data.folder_path.split("/");
      let acc = "";
      for (const seg of segs) {
        acc = acc ? `${acc}/${seg}` : seg;
        crumbsHtml += ` <span>/</span> <a href="/${escapeHtml(username)}/${encodeURI(acc)}" data-link>${escapeHtml(seg)}</a>`;
      }
    }
    crumbsHtml += ` <span>/</span> <span style="color:var(--text);">${escapeHtml(data.slug)}</span>`;
  } else {
    crumbsHtml += ` <span>/</span> <span style="color:var(--text);">p/${escapeHtml(data.short_id)}</span>`;
  }

  const oneTimeDeleteToken = !isNote
    ? sessionStorage.getItem("mdpaste_new_paste_token") || ""
    : "";
  if (oneTimeDeleteToken) {
    sessionStorage.removeItem("mdpaste_new_paste_token");
  }
  const savedDeleteToken = !isNote
    ? localStorage.getItem(`mdpaste_del_${data.short_id}`) || oneTimeDeleteToken
    : "";

  const words = data.content.trim() ? data.content.trim().split(/\s+/).length : 0;
  const readMins = Math.max(1, Math.round(words / 220));
  const rawName = isNote ? data.slug : data.short_id;
  const downloadFilename = /\.(md|markdown)$/i.test(rawName) ? rawName : `${rawName}.md`;

  const appEl = $("#app");
  appEl.innerHTML = `
    <div class="wrap page">
      ${
        oneTimeDeleteToken
          ? `
        <div class="callout anim-in">
          <div>
            <strong>Paste published.</strong> Save this delete token if you ever want to remove it later:
            <code class="mono" style="margin-left:6px;color:var(--cyan);">${escapeHtml(oneTimeDeleteToken)}</code>
          </div>
          <button type="button" class="btn btn-sm" id="copy-del-token">Copy Token</button>
        </div>
      `
          : ""
      }

      <header class="reader-header anim-in">
        <div class="breadcrumbs">${crumbsHtml}</div>

        <div class="reader-title-row">
          <div>
            <h1 class="reader-title">${escapeHtml(data.title)}</h1>
            <div class="reader-meta" style="margin-top:8px;">
              ${
                isNote
                  ? `<span class="badge badge-${escapeHtml(data.visibility)}">${escapeHtml(data.visibility)}</span>`
                  : `<span class="badge badge-cyan">unlisted paste</span>`
              }
              <span>${words} words · ${readMins} min read</span>
              <span>Updated ${formatRelative(data.updated_at || data.created_at)}</span>
              ${data.expires_at ? `<span>Expires ${formatDate(data.expires_at)}</span>` : ""}
            </div>
          </div>

          <div class="reader-actions">
            ${
              isNote && (data.prev || data.next)
                ? `
              <a class="btn btn-sm${data.prev ? "" : " disabled"}" ${data.prev ? `href="${escapeHtml(data.prev.url)}" data-link` : 'aria-disabled="true" style="opacity:0.4;pointer-events:none;"'}>← Prev</a>
              <a class="btn btn-sm${data.next ? "" : " disabled"}" ${data.next ? `href="${escapeHtml(data.next.url)}" data-link` : 'aria-disabled="true" style="opacity:0.4;pointer-events:none;"'}>Next →</a>
            `
                : ""
            }
            ${isNote && data.is_owner ? `<button type="button" class="btn btn-sm btn-primary" id="act-edit">Edit</button>` : ""}
            <button type="button" class="btn btn-sm" id="act-fork">Fork</button>
            <a class="btn btn-sm" href="${escapeHtml(data.raw_url)}" target="_blank" rel="noopener">Raw</a>
            <a class="btn btn-sm" id="act-download" href="${escapeHtml(data.raw_url)}?download=1" download="${escapeHtml(downloadFilename)}">Download .md</a>
            <button type="button" class="btn btn-sm" id="act-copy-link">Copy Link</button>
            <button type="button" class="btn btn-sm" id="act-copy-md">Copy MD</button>
            ${
              (isNote && data.is_owner) || !isNote
                ? `<button type="button" class="btn btn-sm btn-danger" id="act-delete">Delete</button>`
                : ""
            }
          </div>
        </div>
      </header>

      <div class="reader-grid anim-in" id="reader-grid">
        <div class="reader-main">
          <article id="reader-body" class="markdown-body"></article>

          ${
            isNote
              ? `
            <nav class="seq-nav" aria-label="Sequential note navigation">
              ${
                data.prev
                  ? `<a href="${escapeHtml(data.prev.url)}" class="seq-card prev" data-link>
                      <span class="seq-label">← Previous (${escapeHtml(data.prev.slug)})</span>
                      <span class="seq-name">${escapeHtml(data.prev.title)}</span>
                    </a>`
                  : `<div class="seq-card prev disabled">
                      <span class="seq-label">← Previous</span>
                      <span class="seq-name">Start of directory</span>
                    </div>`
              }
              <a href="${escapeHtml(data.folder_url)}" class="seq-index-link" data-link>Index</a>
              ${
                data.next
                  ? `<a href="${escapeHtml(data.next.url)}" class="seq-card next" data-link>
                      <span class="seq-label">Next (${escapeHtml(data.next.slug)}) →</span>
                      <span class="seq-name">${escapeHtml(data.next.title)}</span>
                    </a>`
                  : `<div class="seq-card next disabled">
                      <span class="seq-label">Next →</span>
                      <span class="seq-name">End of directory</span>
                    </div>`
              }
            </nav>
          `
              : ""
          }
        </div>

        <aside class="toc-sidebar" id="toc-sidebar">
          <div class="toc-head">
            <span>On this page</span>
            <button type="button" class="text-btn mono" id="toc-toggle" style="font-size:0.72rem;color:var(--muted);">Hide</button>
          </div>
          <ul class="toc-list" id="toc-list"></ul>
        </aside>
      </div>
    </div>
  `;

  if (oneTimeDeleteToken && $("#copy-del-token")) {
    $("#copy-del-token").addEventListener("click", () =>
      copyText(oneTimeDeleteToken, "Delete token copied")
    );
  }

  const bodyEl = $("#reader-body");
  bodyEl.innerHTML = renderMarkdownWithMath(data.content);
  const headings = hydrateMarkdownContainer(bodyEl);

  const tocSidebar = $("#toc-sidebar");
  const tocList = $("#toc-list");
  const readerGrid = $("#reader-grid");

  if (!headings.length) {
    tocSidebar.style.display = "none";
    readerGrid.classList.add("no-toc");
  } else {
    tocList.innerHTML = headings
      .map(
        (h) => `
        <li class="toc-item level-${h.level}">
          <a href="#${escapeHtml(h.id)}" data-toc-id="${escapeHtml(h.id)}">${escapeHtml(h.label)}</a>
        </li>
      `
      )
      .join("");

    let collapsed = false;
    $("#toc-toggle").addEventListener("click", () => {
      collapsed = !collapsed;
      tocList.style.display = collapsed ? "none" : "";
      $("#toc-toggle").textContent = collapsed ? "Show" : "Hide";
    });

    if (state.tocObserver) state.tocObserver.disconnect();
    state.tocObserver = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            $$(".toc-item a", tocList).forEach((a) =>
              a.classList.toggle("active", a.dataset.tocId === entry.target.id)
            );
            break;
          }
        }
      },
      { rootMargin: "-80px 0px -68% 0px" }
    );
    headings.forEach((h) => {
      const target = document.getElementById(h.id);
      if (target) state.tocObserver.observe(target);
    });
  }

  $("#act-copy-link").addEventListener("click", () =>
    copyText(window.location.href, "Link copied")
  );
  $("#act-copy-md").addEventListener("click", () =>
    copyText(data.content, "Markdown copied")
  );
  $("#act-fork").addEventListener("click", () => {
    renderEditorView({
      title: `${data.title} (fork)`,
      content: data.content,
      dest: state.user ? "directory" : "paste",
      folder: isNote ? data.folder_path : "",
      slug: "",
      visibility: "public",
    });
    history.pushState({}, "", "/");
  });

  if (isNote && data.is_owner && $("#act-edit")) {
    $("#act-edit").addEventListener("click", () => {
      renderEditorView({
        editingExisting: true,
        title: data.title,
        content: data.content,
        dest: "directory",
        folder: data.folder_path,
        slug: data.slug,
        visibility: data.visibility,
      });
    });
  }

  if ($("#act-delete")) {
    $("#act-delete").addEventListener("click", async () => {
      try {
        if (isNote) {
          if (!confirm(`Delete ${data.path}?`)) return;
          await api(`/api/note/${data.username}/${encodeURI(data.path)}`, {
            method: "DELETE",
          });
          showToast("Note deleted");
          navigate(data.folder_url);
        } else {
          const token =
            savedDeleteToken || prompt("Enter the delete token for this paste:") || "";
          if (!token.trim()) return;
          await api(`/api/pastes/${data.short_id}`, {
            method: "DELETE",
            headers: { "X-Delete-Token": token.trim() },
          });
          localStorage.removeItem(`mdpaste_del_${data.short_id}`);
          showToast("Paste deleted");
          navigate("/");
        }
      } catch (err) {
        showToast(err.message, true);
      }
    });
  }

  document.title = `${data.title} — ${state.siteTitle}`;
  animateEntrance(".anim-in");
}

// ── Views: Directory Index ──────────────────────────────────────────────────

function renderDirectoryView(tree) {
  state.currentView = "directory";
  state.currentReaderData = null;
  const isMe = state.user && state.user.username === tree.username;
  updateNavBar(`@${tree.username}`, isMe ? "me" : "");

  let crumbs = `<a href="/${escapeHtml(tree.username)}" data-link>@${escapeHtml(tree.username)}</a>`;
  if (tree.folder_path) {
    let acc = "";
    for (const seg of tree.folder_path.split("/")) {
      acc = acc ? `${acc}/${seg}` : seg;
      crumbs += ` <span>/</span> <a href="/${escapeHtml(tree.username)}/${encodeURI(acc)}" data-link>${escapeHtml(seg)}</a>`;
    }
  }

  const firstFile = tree.files[0] || null;

  const appEl = $("#app");
  appEl.innerHTML = `
    <div class="wrap page stack-md">
      <section class="dir-hero anim-in">
        <div>
          <div class="breadcrumbs">${crumbs}</div>
          <h1 style="margin:6px 0 4px;font-size:1.75rem;letter-spacing:-0.03em;">
            /${escapeHtml(tree.username)}${tree.folder_path ? `/${escapeHtml(tree.folder_path)}` : ""}
          </h1>
          ${tree.bio && !tree.folder_path ? `<p class="muted" style="margin:4px 0 0;">${escapeHtml(tree.bio)}</p>` : ""}
        </div>
        <div class="reader-actions">
          ${
            firstFile
              ? `<a href="${escapeHtml(firstFile.url)}" class="btn btn-primary" data-link>Read from ${escapeHtml(firstFile.slug)} →</a>`
              : ""
          }
          ${
            tree.is_owner
              ? `<button type="button" class="btn" id="dir-new-note">+ New Note Here</button>`
              : ""
          }
        </div>
      </section>

      ${
        tree.is_owner
          ? `
        <div class="drop-banner anim-in" id="dir-dropzone">
          <div>
            <strong style="color:var(--cyan);">Batch upload</strong>
            <span class="muted"> — drag &amp; drop multiple <code>.md</code> files (like <code>0021.md</code>, <code>0022.md</code>) into this directory.</span>
          </div>
          <div class="reader-actions">
            <select id="dir-upload-vis" class="field-select">
              <option value="public">Public</option>
              <option value="unlisted">Unlisted</option>
              <option value="private">Private</option>
            </select>
            <label class="btn btn-sm btn-primary" style="cursor:pointer;">
              Choose .md files
              <input id="dir-file-input" type="file" accept=".md,.markdown,.txt,text/markdown,text/plain" multiple hidden />
            </label>
          </div>
        </div>
      `
          : ""
      }

      <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;" class="anim-in">
        <input id="dir-filter" class="field-input mono" style="max-width:320px;width:100%;"
          type="search" placeholder="Filter files & folders (/)..." />
        <span class="mono muted" style="font-size:0.8rem;">
          ${tree.folders.length} folders · ${tree.files.length} files
        </span>
      </div>

      <div class="dir-list anim-in" id="dir-list">
        ${
          tree.folders.length === 0 && tree.files.length === 0
            ? `<div style="padding:28px;text-align:center;" class="muted">This directory is empty.</div>`
            : ""
        }
        ${tree.folders
          .map(
            (f) => `
          <a href="${escapeHtml(f.url)}" class="dir-row dir-item" data-name="${escapeHtml(f.name.toLowerCase())}" data-link>
            <div class="dir-row-name">
              <svg class="dir-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
                <path d="M3 6a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6z"/>
              </svg>
              <span>${escapeHtml(f.name)}/</span>
            </div>
            <div class="dir-row-title muted">Directory</div>
            <span class="badge">${f.note_count} notes</span>
            <span class="dir-row-date mono muted" style="font-size:0.78rem;">→</span>
          </a>
        `
          )
          .join("")}
        ${tree.files
          .map(
            (file) => `
          <a href="${escapeHtml(file.url)}" class="dir-row dir-item" data-name="${escapeHtml((file.slug + " " + file.title).toLowerCase())}" data-link>
            <div class="dir-row-name">
              <svg class="dir-icon file" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
                <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>
                <polyline points="14 2 14 8 20 8"/>
              </svg>
              <span>${escapeHtml(file.slug)}</span>
            </div>
            <div class="dir-row-title">${escapeHtml(file.title)}</div>
            <span class="badge badge-${escapeHtml(file.visibility)}">${escapeHtml(file.visibility)}</span>
            <span class="dir-row-date mono muted" style="font-size:0.78rem;">${formatBytes(file.size_bytes)} · ${formatRelative(file.updated_at)}</span>
          </a>
        `
          )
          .join("")}
      </div>
    </div>
  `;

  if ($("#dir-new-note")) {
    $("#dir-new-note").addEventListener("click", () => {
      renderEditorView({
        title: "",
        content: "",
        dest: "directory",
        folder: tree.folder_path,
        slug: "",
        visibility: "public",
      });
      history.pushState({}, "", "/");
    });
  }

  if (tree.is_owner) {
    const drop = $("#dir-dropzone");
    const uploadFiles = async (fileList) => {
      const files = Array.from(fileList || []).filter((f) =>
        /\.(md|markdown|txt)$/i.test(f.name) || f.type.startsWith("text/")
      );
      if (!files.length) {
        showToast("No Markdown or text files found.", true);
        return;
      }
      const visibility = $("#dir-upload-vis")?.value || "public";
      const payloadFiles = await Promise.all(
        files.map(async (f) => ({ filename: f.name, content: await f.text() }))
      );
      try {
        const res = await api("/api/notes/batch", {
          method: "POST",
          body: JSON.stringify({
            folder_path: tree.folder_path,
            visibility,
            files: payloadFiles,
          }),
        });
        showToast(`Uploaded ${res.count} file(s)`);
        route();
      } catch (err) {
        showToast(err.message, true);
      }
    };

    $("#dir-file-input").addEventListener("change", (e) => {
      uploadFiles(e.target.files);
      e.target.value = "";
    });
    drop.addEventListener("dragover", (e) => {
      e.preventDefault();
      drop.classList.add("drag-over");
    });
    drop.addEventListener("dragleave", () => drop.classList.remove("drag-over"));
    drop.addEventListener("drop", (e) => {
      e.preventDefault();
      drop.classList.remove("drag-over");
      if (e.dataTransfer?.files?.length) uploadFiles(e.dataTransfer.files);
    });
  }

  const filterInput = $("#dir-filter");
  filterInput.addEventListener("input", () => {
    const q = filterInput.value.trim().toLowerCase();
    $$(".dir-item").forEach((row) => {
      row.style.display = !q || row.dataset.name.includes(q) ? "" : "none";
    });
  });

  document.title = `/${tree.username}${tree.folder_path ? `/${tree.folder_path}` : ""} — ${state.siteTitle}`;
  animateEntrance(".dir-row");
}

// ── Views: Explore, Auth, Settings, Error ───────────────────────────────────

async function renderExploreView() {
  state.currentView = "explore";
  state.currentReaderData = null;
  updateNavBar("explore", "explore");

  const appEl = $("#app");
  appEl.innerHTML = `<div class="wrap page"><p class="mono muted">Loading public directories…</p></div>`;
  try {
    const { users } = await api("/api/explore");
    appEl.innerHTML = `
      <div class="wrap page stack-md">
        <div class="dir-hero anim-in">
          <div>
            <h1 style="font-size:1.85rem;margin-bottom:4px;">Public Directories</h1>
            <p class="muted" style="margin:0;">Browse shared Markdown note collections sorted by recent updates.</p>
          </div>
          <a href="/" class="btn btn-primary" data-link>New Paste</a>
        </div>
        ${
          users.length === 0
            ? `<div class="card muted">No public directories yet. <a href="/signup" data-link style="color:var(--cyan);">Create the first account</a> to publish notes.</div>`
            : `<div class="explore-grid">
                ${users
                  .map(
                    (u) => `
                  <a href="${escapeHtml(u.url)}" class="explore-card anim-in" data-link>
                    <div style="display:flex;justify-content:space-between;align-items:center;">
                      <strong class="mono" style="color:var(--cyan);">@${escapeHtml(u.username)}</strong>
                      <span class="badge">${u.public_notes} notes</span>
                    </div>
                    <p class="muted" style="margin:0;font-size:0.875rem;">${escapeHtml(u.bio || "Markdown notebook directory")}</p>
                    <span class="mono faint" style="font-size:0.74rem;">Updated ${formatRelative(u.last_updated)}</span>
                  </a>
                `
                  )
                  .join("")}
              </div>`
        }
      </div>
    `;
    document.title = `Explore — ${state.siteTitle}`;
    animateEntrance(".anim-in");
  } catch (err) {
    renderErrorView("Failed to load explore", err.message);
  }
}

function renderAuthView(mode) {
  state.currentView = mode;
  state.currentReaderData = null;
  updateNavBar(mode, mode);
  const isSignup = mode === "signup";

  $("#app").innerHTML = `
    <div class="wrap auth-wrap">
      <form class="card stack-md anim-in" id="auth-form">
        <div>
          <h1 style="font-size:1.55rem;margin-bottom:4px;">${isSignup ? "Create your namespace" : "Log in to md.paste"}</h1>
          <p class="muted" style="margin:0;font-size:0.875rem;">
            ${isSignup ? "Claim a /username/ directory for your Markdown notes." : "Access your directories, private notes, and API token."}
          </p>
        </div>

        <label class="form-label">
          <span>Username</span>
          <input id="auth-user" class="field-input mono" type="text" required autocomplete="username" placeholder="palash" />
        </label>

        <label class="form-label">
          <span>Password</span>
          <input id="auth-pass" class="field-input" type="password" required minlength="6" autocomplete="${isSignup ? "new-password" : "current-password"}" />
        </label>

        ${
          isSignup
            ? `<label class="form-label">
                <span>Bio (optional)</span>
                <input id="auth-bio" class="field-input" type="text" maxlength="280" placeholder="Linux, DevOps, and systems notes" />
              </label>`
            : ""
        }

        <button type="submit" class="btn btn-primary" style="width:100%;">
          ${isSignup ? "Sign up & Create Directory" : "Log in"}
        </button>

        <p class="muted" style="margin:0;font-size:0.85rem;text-align:center;">
          ${
            isSignup
              ? `Already have an account? <a href="/login" data-link style="color:var(--cyan);">Log in</a>`
              : state.allowSignups
                ? `Need a /username/ directory? <a href="/signup" data-link style="color:var(--cyan);">Sign up</a>`
                : `Signups are disabled on this instance.`
          }
        </p>
      </form>
    </div>
  `;

  $("#auth-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const username = $("#auth-user").value.trim();
    const password = $("#auth-pass").value;
    const bio = $("#auth-bio")?.value.trim() || "";
    try {
      const res = await api(isSignup ? "/api/auth/signup" : "/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password, bio }),
      });
      state.user = res.user;
      if (res.api_token) {
        sessionStorage.setItem("mdpaste_new_api_token", res.api_token);
      }
      showToast(isSignup ? `Welcome, @${res.user.username}` : `Signed in as @${res.user.username}`);
      navigate(isSignup ? "/settings" : `/${res.user.username}`);
    } catch (err) {
      showToast(err.message, true);
    }
  });
  document.title = `${isSignup ? "Sign up" : "Log in"} — ${state.siteTitle}`;
  animateEntrance(".anim-in");
}

function renderSettingsView() {
  if (!state.user) {
    navigate("/login", true);
    return;
  }
  state.currentView = "settings";
  state.currentReaderData = null;
  updateNavBar("settings", "settings");

  const oneTimeToken = sessionStorage.getItem("mdpaste_new_api_token") || "";
  if (oneTimeToken) sessionStorage.removeItem("mdpaste_new_api_token");
  const origin = window.location.origin;

  $("#app").innerHTML = `
    <div class="wrap page" style="max-width:740px;">
      <div class="stack-md">
        <div class="dir-hero anim-in">
          <div>
            <h1 style="font-size:1.75rem;margin-bottom:4px;">Account &amp; CLI Settings</h1>
            <p class="muted" style="margin:0;">Signed in as <code class="mono" style="color:var(--cyan);">@${escapeHtml(state.user.username)}</code></p>
          </div>
          <button type="button" class="btn btn-danger" id="logout-btn">Log out</button>
        </div>

        <form class="card stack-sm anim-in" id="bio-form">
          <h2 style="font-size:1.1rem;margin:0;">Profile</h2>
          <label class="form-label">
            <span>Directory bio</span>
            <input id="set-bio" class="field-input" type="text" maxlength="280" value="${escapeHtml(state.user.bio || "")}" placeholder="Short note about your directory" />
          </label>
          <div>
            <button type="submit" class="btn btn-primary btn-sm">Save Profile</button>
          </div>
        </form>

        <div class="card stack-sm anim-in">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;">
            <h2 style="font-size:1.1rem;margin:0;">Personal API Token (CLI Uploads)</h2>
            <button type="button" class="btn btn-sm" id="rotate-token-btn">Generate New Token</button>
          </div>
          <p class="muted" style="margin:0;font-size:0.875rem;">
            Use a Bearer token to push notes like <code>0021.md</code>, <code>0022.md</code> straight from your terminal. Generating a new token invalidates the previous one.
          </p>
          <div id="token-display" class="token-box" style="${oneTimeToken ? "" : "display:none;"}">${escapeHtml(oneTimeToken)}</div>
          <div style="margin-top:8px;">
            <div class="mono muted" style="font-size:0.78rem;margin-bottom:6px;">Push a file with curl:</div>
            <pre class="token-box" style="margin:0;color:var(--text);overflow-x:auto;">curl -X PUT \\
  -H "Authorization: Bearer YOUR_TOKEN" \\
  -H "Content-Type: text/markdown" \\
  --data-binary @0021.md \\
  "${escapeHtml(origin)}/api/note/${escapeHtml(state.user.username)}/notes/0021.md"</pre>
          </div>
        </div>
      </div>
    </div>
  `;

  $("#logout-btn").addEventListener("click", async () => {
    await api("/api/auth/logout", { method: "POST" });
    state.user = null;
    showToast("Signed out");
    navigate("/");
  });

  $("#bio-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await api("/api/auth/bio", {
        method: "POST",
        body: JSON.stringify({ bio: $("#set-bio").value }),
      });
      state.user = res.user;
      showToast("Profile updated");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("#rotate-token-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/auth/token", { method: "POST" });
      const box = $("#token-display");
      box.style.display = "";
      box.textContent = res.api_token;
      copyText(res.api_token, "New API token generated & copied");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.title = `Settings — ${state.siteTitle}`;
  animateEntrance(".anim-in");
}

function renderErrorView(title, message) {
  state.currentView = "error";
  state.currentReaderData = null;
  updateNavBar("404", "");
  $("#app").innerHTML = `
    <div class="wrap auth-wrap">
      <div class="card stack-sm anim-in">
        <span class="badge badge-private">Not accessible</span>
        <h1 style="font-size:1.5rem;margin:0;">${escapeHtml(title)}</h1>
        <p class="muted" style="margin:0;">${escapeHtml(message)}</p>
        <div style="margin-top:8px;">
          <a href="/" class="btn btn-primary" data-link>Back to Editor</a>
        </div>
      </div>
    </div>
  `;
  animateEntrance(".anim-in");
}

// ── Route Dispatcher ────────────────────────────────────────────────────────

async function route() {
  const path = decodeURIComponent(window.location.pathname);

  if (path === "/" || path === "/new") {
    renderEditorView();
    return;
  }
  if (path === "/explore") {
    await renderExploreView();
    return;
  }
  if (path === "/login") {
    renderAuthView("login");
    return;
  }
  if (path === "/signup") {
    renderAuthView("signup");
    return;
  }
  if (path === "/settings") {
    renderSettingsView();
    return;
  }

  if (path.startsWith("/p/")) {
    const shortId = path.slice(3).replace(/^\/+|\/+$/g, "");
    try {
      const paste = await api(`/api/pastes/${encodeURIComponent(shortId)}`);
      renderReaderView({ kind: "paste", data: paste });
    } catch (err) {
      renderErrorView("Paste not found", err.message);
    }
    return;
  }

  // User directory or note: /<username> or /<username>/<path>
  try {
    const resolved = await api(`/api/resolve${encodeURI(path)}`);
    if (resolved.kind === "note") {
      renderReaderView({ kind: "note", data: resolved.note });
    } else {
      renderDirectoryView(resolved.directory);
    }
  } catch (err) {
    renderErrorView("Not found", err.message);
  }
}

// ── Global Events & Keyboard Shortcuts ──────────────────────────────────────

function isTypingTarget(el) {
  if (!el) return false;
  const tag = el.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || el.isContentEditable;
}

function setupGlobalListeners() {
  document.addEventListener("click", (e) => {
    const link = e.target.closest("a[data-link]");
    if (!link) return;
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || link.target === "_blank") return;
    e.preventDefault();
    const href = link.getAttribute("href");
    if (href) navigate(href);
  });

  window.addEventListener("popstate", () => route());

  $("#theme-toggle").addEventListener("click", toggleTheme);

  const dialog = $("#shortcuts");
  $("#shortcuts-btn").addEventListener("click", () => {
    if (dialog.open) dialog.close();
    else dialog.showModal();
  });
  $("#footer-shortcuts-btn").addEventListener("click", () => dialog.showModal());
  $("[data-close-shortcuts]").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (e) => {
    if (e.target === dialog) dialog.close();
  });

  document.addEventListener("keydown", (e) => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (isTypingTarget(e.target)) {
      if (e.key === "Escape") e.target.blur();
      return;
    }

    if (e.key === "?") {
      e.preventDefault();
      if (dialog.open) dialog.close();
      else dialog.showModal();
      return;
    }
    if (e.key === "t") {
      e.preventDefault();
      toggleTheme();
      return;
    }
    if (e.key === "n") {
      e.preventDefault();
      navigate("/");
      return;
    }
    if (e.key === "/" && state.currentView === "directory") {
      e.preventDefault();
      $("#dir-filter")?.focus();
      return;
    }
    if (state.currentView === "reader" && state.currentReaderData) {
      const { kind, data } = state.currentReaderData;
      if (e.key === "j" || e.key === "ArrowRight") {
        if (kind === "note" && data.next) {
          e.preventDefault();
          navigate(data.next.url);
        }
      } else if (e.key === "k" || e.key === "ArrowLeft") {
        if (kind === "note" && data.prev) {
          e.preventDefault();
          navigate(data.prev.url);
        }
      } else if (e.key === "e") {
        e.preventDefault();
        ($("#act-edit") || $("#act-fork"))?.click();
      } else if (e.key === "r") {
        e.preventDefault();
        window.open(data.raw_url, "_blank", "noopener");
      } else if (e.key === "d") {
        e.preventDefault();
        $("#act-download")?.click();
      }
    }
  });
}

async function boot() {
  setupGlobalListeners();
  await refreshSession();
  await route();
}

boot();
