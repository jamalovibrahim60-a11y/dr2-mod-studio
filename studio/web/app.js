"use strict";

// The token arrives in the link; keep it for page reloads.
let token = location.hash.slice(1);
try {
  if (token) sessionStorage.setItem("token", token);
  else token = sessionStorage.getItem("token") || "";
} catch (e) { /* private window */ }
history.replaceState(null, "", location.pathname);

const $ = (id) => document.getElementById(id);
const TABS = [["textures", "Textures"], ["audio", "Music and sound"], ["models", "Models"],
              ["other", "Other files"], ["all", "Everything"], ["mine", "My mod"]];
const PAGE = 120;

let state = null;
let tab = "textures";
let shown = [];
let total = 0;
let selected = null;
let listRequest = 0;
let detailRequest = 0;
let keepOriginalSize = true;

// Everything is built with text nodes, so file names can never inject HTML.
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k in node) node[k] = v;
    else node.setAttribute(k, v);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

function toast(text, kind = "", ...extra) {
  const node = el("div", { className: "toast " + kind, title: "Click to close" }, text, ...extra);
  node.onclick = () => node.remove();
  $("toasts").append(node);
  while ($("toasts").children.length > 3) $("toasts").firstChild.remove();
  setTimeout(() => node.remove(), kind || extra.length ? 14000 : 5000);
}

function query(asset, extra = {}) {
  return new URLSearchParams({ wad: asset.wad, path: asset.path, sub: asset.sub.join("."), ...extra }).toString();
}

function link(route, asset, extra = {}) {
  return `/api/${route}?` + query(asset, { ...extra, t: token });
}

async function api(route, options = {}) {
  let response;
  try {
    response = await fetch("/api/" + route, { ...options, headers: { "X-Token": token } });
  } catch (e) {
    throw new Error("The tool is not running any more. Start it again.");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || "Request failed.");
  return data;
}
const post = (route, body) => api(route, { method: "POST", body });

async function attempt(work) {
  try { await work(); } catch (e) { toast(e.message, "error"); }
}

const sameAsset = (a, b) => a && b && a.wad === b.wad && a.path === b.path && a.sub.join(".") === b.sub.join(".");
const shortName = (a) => a.path.split("/").pop() + (a.sub.length ? "  #" + a.sub.join(".") : "");
const sizeText = (n) => n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : n >= 1024 ? Math.round(n / 1024) + " KB" : n + " bytes";

// ---- header, tabs ----------------------------------------------------------

async function refreshState() {
  state = await api("state");
  const enabled = state.changes.filter((c) => c.enabled).length;
  const broken = Object.entries(state.states).filter(([, s]) => s === "changed" || s === "interrupted");
  const status = $("status");
  status.onclick = null;
  status.className = "";
  status.title = "";
  if (!state.game_dir) status.textContent = "";
  else if (broken.some(([, s]) => s === "interrupted")) {
    status.textContent = "Last apply was interrupted. Press Restore.";
    status.className = "broken";
  } else if (broken.length) {
    status.textContent = "Game files changed elsewhere. Forget old backup";
    status.className = "broken";
    status.title = "Click after you have verified the game files in Steam";
    status.onclick = () => attempt(async () => {
      if (!confirm("Only do this after 'Verify integrity of game files' in Steam. Forget the old backup?")) return;
      await post("forget");
      await reloadAll();
    });
  } else if (state.pending) {
    status.textContent = "Changes not in the game yet";
    status.className = "pending";
  } else if (state.modded) {
    status.textContent = `Game is modded (${enabled})`;
    status.className = "modded";
  } else {
    status.textContent = "Game is original";
    status.className = "clean";
  }
  $("modName").hidden = !state.title;
  $("modName").textContent = state.title;
  document.title = state.title ? `${state.title} - DR2 Mod Studio` : "DR2 Mod Studio";
  $("folder").textContent = state.game_dir || "No game folder";
  $("folder").title = state.game_dir ? state.game_dir + " (click to change)" : "";
  $("apply").disabled = !state.game_dir || !state.pending;
  $("restore").disabled = !state.modded && !broken.some(([, s]) => s === "interrupted");
  drawTabs();
}

function drawTabs() {
  $("tabs").replaceChildren(...TABS.map(([id, label]) => el("button", {
    "aria-pressed": String(tab === id),
    onclick: () => { tab = id; drawTabs(); attempt(() => loadList()); },
  }, label, el("small", { textContent: id === "mine" ? state.changes.length : (state.counts[id] || 0) }))));
}

// ---- file list --------------------------------------------------------------

function card(asset, grid) {
  const folder = asset.path.split("/").slice(0, -1).join("/");
  const node = el("button", {
    className: "item" + (asset.enabled === false ? " off" : ""),
    title: asset.path + (asset.sub.length ? "  #" + asset.sub.join(".") : ""),
    "aria-current": String(sameAsset(asset, selected)),
    onclick: () => {
      if (!sameAsset(selected, asset)) keepOriginalSize = true;
      selected = asset;
      for (const other of $("list").children) other.setAttribute("aria-current", String(other === node));
      attempt(showDetail);
    },
  });
  if (grid) {
    const box = el("span", { className: "checker" });
    if (asset.kind === "tga" || asset.kind === "png") {
      box.append(el("img", { loading: "lazy", alt: "", src: link("preview", asset, { size: 160 }),
        onerror: (e) => e.target.replaceWith("No preview") }));
    } else box.append("No preview");
    node.append(box);
  }
  node.append(el("span", { className: "name", textContent: shortName(asset) }),
              el("span", { className: "where", textContent: grid ? folder : `${folder} in ${asset.wad}, ${sizeText(asset.size)}` }));
  if (asset.changed) node.append(el("span", { className: "badge", textContent: asset.enabled === false ? "Off" : "Replaced" }));
  return node;
}

async function loadList(more = false) {
  const request = ++listRequest;
  const text = $("search").value.trim();
  const archive = $("wad").value;
  let items;
  if (tab === "mine") {
    items = state.changes
      .filter((c) => (!archive || c.wad === archive) && c.path.toLowerCase().includes(text.toLowerCase()))
      .map((c) => ({ ...c, changed: true }));
    total = items.length;
    shown = items;
  } else {
    const params = new URLSearchParams({ category: tab, q: text, wad: archive, offset: more ? shown.length : 0, limit: PAGE });
    const data = await api("assets?" + params);
    if (request !== listRequest) return;
    items = data.items;
    total = data.total;
    shown = more ? shown.concat(items) : items;
  }
  const grid = tab === "textures";
  const list = $("list");
  list.className = grid ? "grid" : "rows";
  const nodes = items.map((a) => card(a, grid));
  if (more) list.append(...nodes);
  else { list.replaceChildren(...nodes); list.scrollTop = 0; }
  $("more").hidden = shown.length >= total;
  drawSummary();
}

function drawSummary() {
  let text = `${total} file${total === 1 ? "" : "s"}`;
  if (tab === "mine" && !total) text = "No replacements yet. Pick a file in another tab and drop your own version on it.";
  else if (tab === "models" && !total && !state.scan.running) text = "No GMO models were found in these archives.";
  else if (!total && !state.scan.running) text = "Nothing matches. Try a shorter search or another tab.";
  if (state.scan.running) text += `. Still looking inside .pak files (${state.scan.done} of ${state.scan.total})`;
  $("summary").textContent = text;
}

// ---- detail panel -----------------------------------------------------------

function emptyDetail() {
  $("detail").replaceChildren(
    el("h3", { textContent: "Pick a file" }),
    el("p", { textContent: "1. Choose a texture, track or model from the list." }),
    el("p", { textContent: "2. Drop your own file on it." }),
    el("p", { textContent: "3. Press Apply to game. You can restore the original at any time." }));
}

function describe(kind, info) {
  const parts = [sizeText(info.size)];
  if (info.width) parts.unshift(`${info.width} × ${info.height}, ${info.bpp}-bit`);
  if (info.rate) parts.unshift(`${info.seconds} s, ${info.rate} Hz, ${info.channels === 1 ? "mono" : info.channels + " channels"}`);
  if (info.entries !== undefined) parts.unshift(`${info.entries} entries`);
  return parts.join(", ");
}

function preview(asset, kind, which, version) {
  if (kind === "tga" || kind === "png") {
    return el("div", { className: "checker" },
      el("img", { alt: which === "mine" ? "Your version" : "Version in the game",
        src: link("preview", asset, { which, v: version }),
        onerror: (e) => e.target.replaceWith("This image could not be shown") }));
  }
  if (kind === "ogg") return el("audio", { controls: true, preload: "metadata", src: link("preview", asset, { which, v: version }) });
  return null;
}

const ACCEPT = { tga: ".png,.jpg,.jpeg,.bmp,.webp,.tga", png: ".png,.jpg,.jpeg,.bmp,.webp", ogg: "audio/*,.ogg", gmo: ".gmo", pak: ".pak" };
const DROP_TEXT = { tga: "Drop a PNG, JPG or TGA here, or click to choose", png: "Drop a PNG or JPG here, or click to choose",
  ogg: "Drop an OGG (or MP3/WAV if ffmpeg is installed) here, or click to choose", gmo: "Drop a .gmo model here, or click to choose" };

async function showDetail() {
  if (!selected) return emptyDetail();
  const asset = selected;
  const request = ++detailRequest;
  if (asset.found === false) return showMissing(asset);
  const info = await api("info?" + query(asset));
  if (request !== detailRequest) return;
  const { kind, change } = info;
  const isImage = kind === "tga" || kind === "png";
  const version = change ? change.file : "";

  const keepSize = el("input", { type: "checkbox", checked: keepOriginalSize, onchange: (e) => { keepOriginalSize = e.target.checked; } });
  const picker = el("input", { type: "file", accept: ACCEPT[kind] || "", hidden: true });
  const send = (file) => attempt(() => replaceWith(asset, info, file, keepSize.checked));
  picker.onchange = () => picker.files[0] && send(picker.files[0]);

  const drop = el("button", {
    className: "drop" + (isImage && !change ? " tall" : ""),
    textContent: change ? "Drop another file to change it" : (DROP_TEXT[kind] || "Drop a replacement file here, or click to choose"),
    onclick: () => picker.click(),
    ondragover: (e) => { e.preventDefault(); drop.classList.add("over"); },
    ondragleave: () => drop.classList.remove("over"),
    ondrop: (e) => { e.preventDefault(); drop.classList.remove("over"); if (e.dataTransfer.files[0]) send(e.dataTransfer.files[0]); },
  });

  const before = el("div", { className: "side" }, el("h4", { textContent: "In the original game" }),
    preview(asset, kind, "original", ""), el("p", { className: "muted", textContent: describe(kind, info.original) }));
  const after = el("div", { className: "side" }, el("h4", { textContent: "Your version" }),
    change && preview(asset, kind, "mine", version),
    change && el("p", { className: "muted", textContent: `${change.source}: ${describe(kind, info.mine)}` }),
    drop);

  const parts = [
    el("div", {}, el("h3", { textContent: shortName(asset) }),
      el("p", { className: "muted", textContent: `${asset.path} in ${asset.wad}` })),
    el("div", { className: "compare" + (isImage ? "" : " stack") }, before, after),
    picker,
  ];
  if (kind === "tga" || kind === "png") parts.push(el("label", { className: "check" }, keepSize, "Resize my image to the original size"));

  if (change) {
    parts.push(el("label", { className: "check" },
      el("input", { type: "checkbox", checked: change.enabled, onchange: (e) => attempt(async () => {
        await post("toggle?" + query(asset, { enabled: e.target.checked ? 1 : 0 }));
        await afterChange();
      }) }), "Include this replacement when applying"));
  }

  const save = (label, extra) => el("button", { textContent: label, onclick: () => { location.href = link("download", asset, extra); } });
  parts.push(el("div", { className: "actions" },
    kind === "tga" && save("Save original as PNG", { as: "png" }),
    save("Save original file", {}),
    change && el("button", { textContent: "Remove my replacement", onclick: () => attempt(async () => {
      await post("remove?" + query(asset));
      await afterChange();
    }) })));

  if (kind === "gmo") parts.push(el("p", { className: "note", textContent: "Models have no 3D preview. You can swap in another GMO file, for example one saved from another character. FBX and OBJ import is not supported." }));
  if (kind === "pak") parts.push(el("p", { className: "note", textContent: "This is a container. Its textures and models are listed separately as #0, #1 and so on. Search for its name to see them." }));

  const values = (change && info.mine) || info.original;
  if (values.numbers || values.text !== undefined) parts.push(editor(asset, values));

  $("detail").replaceChildren(...parts.filter(Boolean));
}

// A saved replacement for a file this game folder does not have.
function showMissing(asset) {
  $("detail").replaceChildren(
    el("h3", { textContent: shortName(asset) }),
    el("p", { className: "muted", textContent: `${asset.path} in ${asset.wad}` }),
    el("p", { className: "note", textContent: "This game folder does not contain that file, perhaps after a game update. Remove this replacement so the others can be applied." }),
    el("div", { className: "actions" }, el("button", { textContent: "Remove my replacement", onclick: () => attempt(async () => {
      await post("remove?" + query(asset));
      selected = null;
      await refreshState();
      await loadList();
      emptyDetail();
    }) })));
}

// Small files (such as .loop) can be edited by hand.
function editor(asset, values) {
  let collect;
  let body;
  if (values.numbers) {
    const inputs = values.numbers.map((n) => el("input", { type: "number", min: 0, max: 4294967295, step: 1, value: n }));
    body = el("div", { className: "numbers" }, ...inputs.flatMap((input, i) => [el("label", { textContent: "Value " + (i + 1) }), input]));
    collect = () => {
      const view = new DataView(new ArrayBuffer(inputs.length * 4));
      inputs.forEach((input, i) => {
        const n = Number(input.value);
        if (input.value === "" || !Number.isInteger(n) || n < 0 || n > 4294967295) throw new Error("Use whole numbers from 0 to 4294967295.");
        view.setUint32(i * 4, n, true);
      });
      return view.buffer;
    };
  } else {
    const area = el("textarea", { value: values.text });
    body = area;
    collect = () => area.value;
  }
  return el("div", { className: "side" }, el("h4", { textContent: "Edit contents" }),
    el("p", { className: "note", textContent: "Advanced. The meaning of these values is not documented. For loop files they are probably loop positions, so change one thing at a time and test." }),
    body,
    el("div", { className: "actions" }, el("button", { textContent: "Save as my version", onclick: () => attempt(async () => {
      await post("replace?" + query(asset, { name: "edited " + asset.path.split("/").pop() }), collect());
      toast("Saved to your mod.");
      await afterChange();
    }) })));
}

// Read exact pixel values (no alpha rounding) using WebGL.
async function pixels(file, width, height) {
  const options = { premultiplyAlpha: "none", colorSpaceConversion: "none" };
  let bitmap = await createImageBitmap(file, options);
  const w = width || bitmap.width;
  const h = height || bitmap.height;
  if (w !== bitmap.width || h !== bitmap.height) {
    bitmap = await createImageBitmap(bitmap, { ...options, resizeWidth: w, resizeHeight: h, resizeQuality: "high" });
  }
  const gl = new OffscreenCanvas(1, 1).getContext("webgl");
  if (gl && w <= gl.getParameter(gl.MAX_TEXTURE_SIZE) && h <= gl.getParameter(gl.MAX_TEXTURE_SIZE)) {
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
    gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE);
    gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, bitmap);
    gl.bindFramebuffer(gl.FRAMEBUFFER, gl.createFramebuffer());
    const texture = gl.getParameter(gl.TEXTURE_BINDING_2D);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
    if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) === gl.FRAMEBUFFER_COMPLETE) {
      const data = new Uint8Array(w * h * 4);
      gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, data);
      gl.getExtension("WEBGL_lose_context")?.loseContext();
      return { data, width: w, height: h };
    }
  }
  const context = new OffscreenCanvas(w, h).getContext("2d");
  context.drawImage(bitmap, 0, 0);
  return { data: context.getImageData(0, 0, w, h).data, width: w, height: h };
}

async function replaceWith(asset, info, file, keepSize) {
  const extra = { name: file.name, mode: "file" };
  let body = file;
  const isImage = info.kind === "tga" || info.kind === "png";
  if (isImage && !file.name.toLowerCase().endsWith(".tga")) {
    const wanted = keepSize && info.original.width ? [info.original.width, info.original.height] : [0, 0];
    let image;
    try { image = await pixels(file, ...wanted); }
    catch (e) { throw new Error("Your browser could not read that image. Use PNG, JPG or TGA."); }
    body = image.data;
    Object.assign(extra, { mode: "rgba", width: image.width, height: image.height });
  }
  const result = await post("replace?" + query(asset, extra), body);
  toast(`Added to your mod: ${shortName(asset)}. Press Apply to game when ready.`);
  result.warnings.forEach((w) => toast(w, "warn"));
  await afterChange();
}

async function afterChange() {
  await refreshState();
  const scroll = $("list").scrollTop;
  if (tab === "mine") await loadList();
  else {
    const changes = new Map(state.changes.map((c) => [`${c.wad}|${c.path}|${c.sub.join(".")}`, c]));
    shown = shown.map((a) => {
      const c = changes.get(`${a.wad}|${a.path}|${a.sub.join(".")}`);
      return { ...a, changed: !!c, enabled: c ? c.enabled : undefined };
    });
    $("list").replaceChildren(...shown.map((a) => card(a, tab === "textures")));
  }
  $("list").scrollTop = scroll;
  if (selected && tab === "mine" && !state.changes.some((c) => sameAsset(c, selected))) selected = null;
  await showDetail();
}

// ---- choosing the game folder -------------------------------------------------

async function openFolder(path) {
  const result = await post("open", JSON.stringify({ path }));
  result.problems.forEach((p) => toast(p, "warn"));
  selected = null;
  await reloadAll();
}

// Clicking a folder puts its address in the box. Only that click may do so:
// a slow first load must never overwrite an address the user has already pasted.
async function browse(path, fillBox = true) {
  const data = await api("dirs?" + new URLSearchParams({ path: path || "" }));
  if (fillBox) $("path").value = data.path;
  const row = (text, target) => el("button", { type: "button", className: "plain", textContent: text, onclick: () => attempt(() => browse(target)) });
  $("dirs").replaceChildren(
    ...(data.parent ? [row("Up one folder", data.parent)] : []),
    ...data.drives.map((d) => row("Drive " + d, d)),
    ...data.dirs.map((d) => row(d.name, d.path)));
}

async function showWelcome() {
  $("workspace").hidden = true;
  $("welcome").hidden = false;
  $("back").hidden = !state.game_dir;
  $("path").value = state.game_dir || state.last_dir || "";
  const found = await api("candidates");
  $("candidates").replaceChildren(...found.map((path) => el("button", { className: "primary", textContent: "Open " + path, onclick: () => attempt(() => openFolder(path)) })));
  await browse(state.game_dir || "", false);
}

let scanTimer = null;
async function reloadAll() {
  await refreshState();
  if (!state.game_dir) return showWelcome();
  $("welcome").hidden = true;
  $("workspace").hidden = false;
  const chosen = $("wad").value;
  $("wad").replaceChildren(el("option", { value: "", textContent: "All archives" }),
    ...state.wads.map((w) => el("option", { value: w, textContent: w })));
  $("wad").value = state.wads.includes(chosen) ? chosen : "";
  await loadList();
  await showDetail();
  watchScan();
}

function watchScan() {
  clearTimeout(scanTimer);
  if (!state.scan.running) return;
  scanTimer = setTimeout(() => attempt(async () => {
    await refreshState();
    drawSummary();
    // Reload once there is something new to see, without losing the user's place.
    if (!state.scan.running || (!shown.length && tab !== "mine")) await loadList();
    watchScan();
  }), 1000);
}

// ---- buttons ------------------------------------------------------------------

async function busy(button, label, work) {
  const old = button.textContent;
  button.textContent = label;
  $("apply").disabled = $("restore").disabled = true;
  try { await work(); }
  catch (e) { toast(e.message, "error"); }
  button.textContent = old;
  await attempt(refreshState);
}

$("apply").onclick = () => busy($("apply"), "Applying…", async () => {
  const { count } = await post("apply");
  toast(count ? `Applied ${count} replacement${count === 1 ? "" : "s"}. Start the game to see them.` : "Applied. The game is back to original.");
});
$("restore").onclick = () => busy($("restore"), "Restoring…", async () => {
  await post("restore");
  toast("The game files are original again. Your replacements are still saved in My mod.");
});
$("folder").onclick = () => attempt(showWelcome);
$("back").onclick = () => attempt(reloadAll);
$("openForm").onsubmit = (e) => { e.preventDefault(); attempt(() => openFolder($("path").value)); };
$("more").onclick = () => attempt(() => loadList(true));
$("wad").onchange = () => attempt(() => loadList());
let typing = null;
$("search").oninput = () => { clearTimeout(typing); typing = setTimeout(() => attempt(() => loadList()), 250); };
$("export").onclick = () => {
  if (!state.changes.some((c) => c.enabled)) return toast("There is nothing to export yet.", "warn");
  location.href = "/api/export?t=" + encodeURIComponent(token);
};
$("import").onclick = () => $("importFile").click();
// Resolves to "current", "new", or null when the person cancels.
function askImportTarget(name) {
  const dialog = $("importDialog");
  $("importName").textContent = "\u201c" + name + "\u201d";
  dialog.returnValue = "";
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => {
      resolve(["current", "new"].includes(dialog.returnValue) ? dialog.returnValue : null);
    }, { once: true });
    dialog.showModal();
  });
}

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

$("importFile").onchange = () => attempt(async () => {
  const file = $("importFile").files[0];
  $("importFile").value = ""; // so choosing the same file again still works
  if (!file) return;
  // With nothing in the mod yet there is nothing to keep apart, so just add.
  const into = state.changes.length ? await askImportTarget(file.name) : "current";
  if (!into) return;
  const button = $("import");
  button.disabled = true;
  button.textContent = "Importing…";
  try {
    const r = await post("import?" + new URLSearchParams({ into, name: file.name }), file);
    const skipped = r.skipped ? ` Skipped ${r.skipped} that do not match your game.` : "";
    if (into === "new") {
      if (!r.url) toast("Nothing in that mod matches your game, so no window was opened." + skipped, "warn");
      else toast(`Opened ${plural(r.added, "replacement")} in a new window. Your own mod is untouched.` + skipped, "",
        el("a", { href: r.url, target: "_blank", rel: "noopener", textContent: " No window? Click here." }));
    } else {
      const replaced = r.replaced ? ` ${plural(r.replaced, "file")} you had already changed now use the imported version.` : "";
      toast(`Added ${plural(r.added, "replacement")} to your mod.` + replaced + skipped, r.added ? "" : "warn");
      await afterChange();
    }
  } finally {
    button.disabled = false;
    button.textContent = "Import a mod";
  }
});
$("quit").onclick = () => attempt(async () => {
  await post("quit");
  document.body.replaceChildren(el("main", { id: "welcome" }, el("div", { className: "welcome" }, el("h2", { textContent: "DR2 Mod Studio has stopped. You can close this tab." }))));
});

// Dropping a file outside the drop box must not navigate away from the tool.
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => e.preventDefault());

attempt(reloadAll);
