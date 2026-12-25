// All incident content is untrusted. Render it as text, including local JSON uploads.
const $ = id => document.getElementById(id);
function node(tag, text, style = "") {
  const el = document.createElement(tag);
  el.className = style;
  el.textContent = text;
  return el;
}
const utc = date => new Date(date).toISOString().slice(11, 23);
const number = x => Number(x.toFixed(2));
let samples, snapshot, report, evidence, cited;
let filter = "All";

async function request(path, body) {
  const options = body ? {
    method: "POST", headers: {"X-Dashboard":"local","Content-Type":"application/json"}, body: JSON.stringify(body)
  } : {};
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw Error("Cannot reach the investigator server. Start it from the project folder, then reload this page. " +
      "Command: uv run --frozen --extra antigravity --env-file .env investigator serve");
  }
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw Error(typeof error.detail === "string" ? error.detail :
      "Could not read the incident. Check the snapshot fields and time range.");
  }
  return response.json();
}
function showError(error) {
  $("error").hidden = false;
  $("error").textContent = error.message;
}

function showIncident(incident) {
  $("overview").hidden = false;
  $("reportHelp").hidden = $("result").hidden = $("error").hidden = true;
  $("save").disabled = true;
  $("run").disabled = !snapshot;
  $("context").textContent = incident.service + "  /  Incident review";
  $("symptom").textContent = incident.symptom;
  const start = new Date(incident.start).toISOString();
  const end = new Date(incident.end).toISOString();
  $("time").textContent = start.slice(0,10) + "   " + utc(start).slice(0,8) + " – " +
    (start.slice(0,10) === end.slice(0,10) ? "" : end.slice(0,10) + " ") + utc(end).slice(0,8) + " UTC";
}

function showReport(data) {
  const {diagnosis, stats} = data;
  showIncident(data.incident);
  report = data;
  $("reportHelp").textContent = snapshot ?
    "Export report saves the diagnosis and citations as JSON. Use Open JSON to read it again." :
    "Saved report · View only. Open a snapshot or start a new investigation to run again.";
  $("reportHelp").hidden = false;
  cited = new Set(diagnosis.evidence_ids);
  // The sample and local runs have a complete snapshot. An imported report has only citations.
  const rows = [...(snapshot?.observations || []), ...data.evidence];
  evidence = [...new Map(rows.map(r => [r.id, r])).values()];
  $("mode").textContent = stats.provider === "codex" ? "Saved Codex run" :
    stats.provider === "local" ? "Local rules" : [stats.provider, stats.mode, stats.harness].filter(Boolean).join(" / ");
  $("verdict").textContent = diagnosis.status === "likely" ? "Likely source" : "Inconclusive";
  $("service").textContent = diagnosis.service || "More evidence needed";
  $("cause").textContent = diagnosis.cause;
  $("next").replaceChildren(...diagnosis.next_steps.map(s => node("li",s)));
  $("alternatives").replaceChildren(...diagnosis.alternatives.map(s => node("li",s)));
  $("alternatives").parentElement.hidden = !diagnosis.alternatives.length;
  $("citations").replaceChildren(...data.evidence.map(item => {
    const chip = node("button",item.id,"chip");
    chip.title = item.summary || item.source;
    chip.onclick = () => {
      showEvidence("All");
      document.getElementById("row-" + item.id)?.focus();
    };
    return chip;
  }));
  $("elapsed").textContent = number(stats.duration_ms) + " ms";
  $("stats").textContent = [stats.retrieval,stats.variant, stats.calls.length + " tool calls",
    stats.input_tokens ? stats.input_tokens + stats.output_tokens + " tokens" : ""].filter(Boolean).join(" · ");
  $("calls").replaceChildren(...stats.calls.map(call => {
    const row = node("div","","row activity");
    row.append(node("span", call.tool), node("span", call.returned + " rows   ·   " + number(call.ms || 0) + " ms"));
    return row;
  }));
  $("only").checked = false;
  showEvidence("All");
  const ids = [...new Set(evidence.filter(r => r.kind === "span" && r.trace_id).map(r => r.trace_id))];
  $("tracePanel").hidden = !ids.length;
  $("traces").replaceChildren(...ids.map(id => new Option("Trace " + id.slice(-10),id)));
  if (ids.length) showTrace();
  $("save").disabled = $("reportHelp").hidden = $("result").hidden = false;
}

function showTrace() {
  const spans = evidence.filter(s => s.kind === "span" && s.trace_id === $("traces").value);
  const start = s => Date.parse(s.timestamp);
  spans.sort((a,b) => start(a) - start(b));
  const first = start(spans[0]);
  const total = Math.max(1,...spans.map(s => start(s) - first + (s.duration_ms || 0)));
  $("waterfall").replaceChildren(...spans.map(s => {
    const lane = node("button","","lane" + (s.error ? " failed" : ""));
    lane.title = s.summary;
    const track = node("span","","track");
    const bar = node("i","");
    bar.style.left = (100 * (start(s) - first) / total) + "%";
    bar.style.width = (100 * (s.duration_ms || 0) / total) + "%";
    track.append(bar);
    lane.append(node("span",s.service), track, node("span",number(s.duration_ms || 0) + " ms","mono"));
    lane.onclick = () => {
      $("only").checked = false;
      showEvidence("Spans");
      $("row-" + s.id).focus();
    };
    return lane;
  }));
}

function showEvidence(tab) {
  filter = tab;
  const kinds = {All:null,Metrics:"metric",Logs:"log",Spans:"span",Runbooks:"document"};
  const rows = evidence.filter(r => !$("only").checked || cited.has(r.id));
  $("tabs").replaceChildren(...Object.keys(kinds).map(label => {
    const button = node("button",label);
    button.setAttribute("aria-pressed",label === filter);
    button.onclick = () => showEvidence(label);
    return button;
  }));
  const shown = rows.filter(row => !kinds[filter] || (row.kind || "document") === kinds[filter]);
  $("evidence").replaceChildren(...shown.map(item => {
    const entry = node("div","","entry");
    entry.id = "row-" + item.id;
    entry.tabIndex = -1;
    const title = node("div","","row");
    title.append(node("span",item.id,cited.has(item.id) ? "badge" : "mono"),
      node("b",item.service,item.error ? "failed" : ""),
      node("span",item.timestamp ? utc(item.timestamp) : item.source,"sub"));
    entry.append(title, node("p", item.summary || item.text));
    return entry;
  }));
  $("evidence").scrollTop = 0;
  if (!shown.length) $("evidence").append(node("p","No matching evidence.","sub"));
}

// Serialize requests so switching cases cannot attach a stale diagnosis to the next case.
function enableSettings() {
  $("investigator").disabled = false;
  const own = !$("setup").hidden || importedGuides;
  const rules = $("investigator").value === "rules";
  $("harness").disabled = rules;
  $("retrieval").disabled = rules || (own && !guides.length);
  if (own && !guides.length) $("retrieval").value = "local";
  const hosted = $("retrieval").value === "pinecone";
  $("configuration").textContent = own ? (rules ? "Local analysis uses the loaded evidence and uploaded guides only." :
    hosted ? "Runbooks and queries go to Pinecone. AI uses provider quota and receives evidence and passages." :
    "AI sends incident evidence and retrieved passages to the model provider and uses API quota.") : replayHint;
  if (importedGuides) $("configuration").prepend("Saved inputs · " + guides.length + " runbooks. ");
}
$("retrieval").onchange = $("investigator").onchange = enableSettings;
let replayHint = "";
async function action(fn) {
  $("fields").disabled = $("own").disabled = $("replay").disabled = true;
  $("error").hidden = true;
  $("investigator").disabled = $("harness").disabled = $("retrieval").disabled = true;
  $("cases").disabled = $("run").disabled = $("open").disabled = true;
  try { await fn(); } catch (error) { showError(error); }
  finally {
    $("fields").disabled = $("own").disabled = $("replay").disabled = false;
    $("cases").disabled = $("open").disabled = false;
    $("run").disabled = !snapshot;
    enableSettings();
    $("progress").hidden = true;
  }
}
async function selectCase() {
  const id = $("cases").value;
  if (id === "upload") return;
  importedGuides = false;
  guides = [];
  const saved = {sample: ["01", "/sample-report"], demo: ["09", "/demo-report"]}[id];
  snapshot = samples.find(item => item.id === (saved ? saved[0] : id)).snapshot;
  showIncident(snapshot.incident);
  // Selecting a case never spends model quota. Only Investigate starts an AI run.
  if (saved) showReport(await request(saved[1]));
}
$("cases").onchange = () => action(selectCase);
$("only").onchange = () => showEvidence(filter);
$("traces").onchange = showTrace;
$("run").onclick = () => action(async () => {
  $("reportHelp").hidden = $("result").hidden = true;
  $("save").disabled = true;
  $("progress").hidden = false;
  const input = investigationInput();
  const mode = $("investigator").value;
  if (mode === "rules") {
    $("progress").textContent = "Investigating with local rules…";
    showReport(await request("/investigate",input));
  } else {
    const params = new URLSearchParams({mode, harness: $("harness").value, retrieval: $("retrieval").value});
    const job = await request("/agent-investigations?" + params,input);
    const started = Date.now();
    let result = job;
    while (result.status === "running") {
      $("progress").textContent = (result.stage || "Starting investigation") + " · " + Math.floor((Date.now() - started) / 1000) +
        " seconds · Model calls may take several minutes with free-tier pacing.";
      await new Promise(resolve => setTimeout(resolve,2000));
      result = await request("/agent-investigations/" + job.id);
    }
    const warning = result.upload_removed === false ?
      " Check Pinecone for remaining documents in " + result.cleanup_namespace + "." : "";
    if (result.status !== "completed") throw Error((result.error || "Investigation did not complete.") + warning);
    showReport(result.report);
    if (warning) showError(Error(warning));
  }
  if (!$("setup").hidden) {
    $("overview").scrollIntoView({block:"start"});
    return;
  }
  if ($("cases").value === "sample") $("cases").value = "01";
  if ($("cases").value === "demo") $("cases").value = "09";
});
$("open").onclick = () => $("file").click();
$("file").onchange = () => action(async () => {
  const file = $("file").files[0];
  $("file").value = "";
  if (!file) return;
  if (file.size > 5000000) throw Error("Choose a JSON file smaller than 5 MB.");
  const parsed = JSON.parse(await file.text());
  const bundle = parsed?.snapshot && Array.isArray(parsed.runbooks);
  const data = bundle ? parsed.snapshot : parsed;
  if (bundle && (data.diagnosis || parsed.runbooks.length > 10 ||
      parsed.runbooks.some(g => typeof g?.service !== "string" || typeof g?.text !== "string")))
    throw Error("Invalid saved investigation inputs.");
  if (!data?.incident || (data.diagnosis ?
    !Array.isArray(data.evidence) || !Array.isArray(data.stats?.calls) : !Array.isArray(data.observations))) {
    throw Error("Choose a snapshot or report exported by Incident Investigator.");
  }
  switchSource(false);
  if (bundle) {
    importedGuides = true;
    guides = parsed.runbooks;
    $("retrieval").value = "local";
  }
  $("cases").querySelector('[value="upload"]')?.remove();
  const upload = new Option("Imported · " + file.name,"upload",true,true);
  upload.disabled = true;
  $("cases").add(upload);
  snapshot = data.diagnosis ? null : data;
  if (snapshot) showIncident(snapshot.incident);
  else showReport(data);
});
function downloadJSON(filename, data) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}));
  const link = node("a","");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
$("save").onclick = () => downloadJSON("incident-report.json",report);
$("saveInputs").onclick = () => downloadJSON("incident-inputs.json",investigationInput());

let guides = [];
let importedGuides = false;
function investigationInput() {
  // An empty uploaded library must stay empty on replay.
  return $("setup").hidden && !importedGuides ? snapshot : {snapshot, runbooks: guides};
}
function clearCapture() {
  importedGuides = false;
  $("backup").hidden = true;
  guides = [];
  if (!$("setup").hidden) $("retrieval").value = "local";
  snapshot = null;
  $("counts").textContent = "";
  $("overview").hidden = $("reportHelp").hidden = $("result").hidden = $("error").hidden = true;
  $("save").disabled = true;
  $("controls").hidden = !$("setup").hidden;
}

function switchSource(own) {
  $("setup").hidden = !own;
  $("examples").hidden = own;
  $("own").setAttribute("aria-pressed", own);
  $("replay").setAttribute("aria-pressed", !own);
  if (own) $("retrieval").value = "local";
  clearCapture();
  enableSettings();
}

$("own").onclick = () => {
  if ($("setup").hidden) switchSource(true);
};
$("replay").onclick = () => {
  if (!$("setup").hidden) {
    switchSource(false);
    if ($("cases").value === "upload") $("cases").value = "sample";
    action(selectCase);
  }
};
const now = Date.now();
$("start").value = new Date(now - 900000).toISOString().slice(0,16);
$("end").value = new Date(now).toISOString().slice(0,16);
$("setup").oninput = clearCapture;
$("clearGuides").onclick = () => {
  $("guides").value = "";
  $("guides").onchange();
};
$("guides").onchange = () => {
  $("clearGuides").hidden = true;
  clearCapture();
  $("mapping").replaceChildren();
  const files = [...$("guides").files];
  if (files.length > 10 || files.some(f => !/\.md$/i.test(f.name) || f.size > 100000)) {
    $("guides").value = "";
    return showError(Error("Select up to 10 .md files of 100 KB or less each."));
  }
  $("clearGuides").hidden = !files.length;
  for (const file of files) {
    const label = node("label","Service for " + file.name);
    const input = document.createElement("input");
    input.value = file.name.slice(0,-3);
    input.required = true;
    label.append(input);
    $("mapping").append(label);
  }
};

$("setup").onsubmit = event => {
  event.preventDefault();
  clearCapture();
  action(async () => {
    const incident = {service: $("affected").value.trim(), symptom: $("question").value.trim(),
      start: $("start").value + "Z", end: $("end").value + "Z"};
    const duration = Date.parse(incident.end) - Date.parse(incident.start);
    if (!incident.service || !incident.symptom) throw Error("Enter a symptom and affected service.");
    if (!(duration > 0 && duration <= 3600000)) throw Error("Choose a positive UTC window of up to one hour.");
    const body = {incident};
    for (const key of ["jaeger","prometheus","opensearch"]) {
      const url = new URL($(key).value);
      if (!["http:","https:"].includes(url.protocol) || url.username || url.password || url.search || url.hash)
        throw Error("Use HTTP or HTTPS base URLs without credentials, queries or fragments.");
      body[key] = url.href;
    }
    const names = $("mapping").querySelectorAll("input");
    for (const [i, file] of [...$("guides").files].entries()) {
      const service = names[i].value.trim();
      if (!/^[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,127}$/.test(service))
        throw Error("Check the service for " + file.name + ". Use letters, numbers, underscores, dots or hyphens.");
      const text = await file.text();
      if (text.includes("\0") || !text.split("\n").some(line => line.trim() && !line.startsWith("#")))
        throw Error("Add troubleshooting text below the heading in " + file.name);
      guides.push({service,text});
    }
    $("progress").hidden = false;
    $("progress").textContent = "Reading traces, logs and metrics…";
    const data = await request("/capture",body);
    const rows = data.snapshot.observations;
    const label = (n, noun) => n + " " + noun + (n === 1 ? "" : "s");
    const count = kind => label(rows.filter(row => row.kind === kind).length, kind);
    $("counts").textContent = ["Jaeger · " + count("span"), "OpenSearch · " + count("log"),
      "Prometheus · " + count("metric"), label(guides.length,"runbook")].join("   /   ");
    if (data.issues.length) $("counts").append(node("div","Failed queries · " + data.issues.join(", "),"failed"));
    if (!rows.length) throw Error("No evidence found. Check the service name, UTC window and connections.");
    snapshot = data.snapshot;
    $("backup").hidden = false;
    showIncident(snapshot.incident);
    $("controls").hidden = false;
    $("counts").scrollIntoView({block:"center"});
  });
};

action(async () => {
  const config = await request("/configuration");
  for (const option of $("investigator").options) option.disabled = option.value !== "rules" && !config.ai_enabled;
  for (const option of $("harness").options) option.disabled = !config.harnesses.includes(option.value);
  $("retrieval").querySelector('[value="pinecone"]').disabled = !config.pinecone_enabled;
  replayHint = config.ai_enabled ?
    "AI provider · " + config.provider + ". Choose an investigator, harness and runbook search, then click Investigate." :
    "AI is unavailable. Load the server's API key from .env to enable agents. Local rules work without a key.";
  samples = await request("/examples");
  $("cases").add(new Option("Saved Codex report · Checkout timeouts","sample"));
  $("cases").add(new Option("Saved Codex report · OpenTelemetry Demo","demo"));
  for (const item of samples) {
    $("cases").add(new Option(item.id + " · " + item.snapshot.incident.symptom,item.id));
  }
  await selectCase();
});
