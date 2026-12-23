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
    method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify(body)
  } : {};
  const response = await fetch(path, options);
  if (!response.ok) throw Error("Could not read the incident. Check the snapshot fields and time range.");
  return response.json();
}
function showError(error) {
  $("error").hidden = false;
  $("error").textContent = error.message;
}

function showIncident(incident) {
  $("overview").hidden = false;
  $("result").hidden = $("error").hidden = true;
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
  cited = new Set(diagnosis.evidence_ids);
  // The sample and local runs have a complete snapshot. An imported report has only citations.
  const rows = [...(snapshot?.observations || []), ...data.evidence];
  evidence = [...new Map(rows.map(r => [r.id, r])).values()];
  $("mode").textContent = stats.provider === "codex" ? "Saved Codex run" :
    stats.provider === "local" ? "Local rules" : stats.provider + " / " + stats.mode;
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
  $("save").disabled = $("result").hidden = false;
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
async function action(fn) {
  $("cases").disabled = $("run").disabled = $("open").disabled = true;
  try { await fn(); } catch (error) { showError(error); }
  finally {
    $("cases").disabled = $("open").disabled = false;
    $("run").disabled = !snapshot;
  }
}
async function selectCase() {
  const id = $("cases").value;
  if (id === "upload") return;
  const saved = {sample: ["01", "/sample-report"], demo: ["09", "/demo-report"]}[id];
  snapshot = samples.find(item => item.id === (saved ? saved[0] : id)).snapshot;
  showIncident(snapshot.incident);
  showReport(await (saved ? request(saved[1]) : request("/investigate",snapshot)));
}
$("cases").onchange = () => action(selectCase);
$("only").onchange = () => showEvidence(filter);
$("traces").onchange = showTrace;
$("run").onclick = () => action(async () => {
  showReport(await request("/investigate",snapshot));
  if ($("cases").value === "sample") $("cases").value = "01";
  if ($("cases").value === "demo") $("cases").value = "09";
});
$("open").onclick = () => $("file").click();
$("file").onchange = () => action(async () => {
  const file = $("file").files[0];
  $("file").value = "";
  if (!file) return;
  if (file.size > 5000000) throw Error("Choose a JSON file smaller than 5 MB.");
  const data = JSON.parse(await file.text());
  if (!data?.incident || !(Array.isArray(data.observations) || data.diagnosis)) {
    throw Error("Choose a snapshot or report from the investigator CLI.");
  }
  $("cases").querySelector('[value="upload"]')?.remove();
  const upload = new Option("Imported · " + file.name,"upload",true,true);
  upload.disabled = true;
  $("cases").add(upload);
  snapshot = data.diagnosis ? null : data;
  if (snapshot) showIncident(snapshot.incident);
  else showReport(data);
});
$("save").onclick = () => {
  const url = URL.createObjectURL(new Blob([JSON.stringify(report,null,2)],{type:"application/json"}));
  const link = node("a","");
  link.href = url;
  link.download = "incident-report.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
action(async () => {
  samples = await request("/examples");
  $("cases").add(new Option("Saved Codex report · Checkout timeouts","sample"));
  $("cases").add(new Option("Saved Codex report · OpenTelemetry Demo","demo"));
  for (const item of samples) {
    $("cases").add(new Option(item.id + " · " + item.snapshot.incident.symptom,item.id));
  }
  await selectCase();
});
