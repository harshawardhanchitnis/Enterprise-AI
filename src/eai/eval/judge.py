"""Phase 5: the model judge, its calibration against a person's labels (Cohen's kappa), and the labelling page.

The judge is a free model from another family than the one that answered: Gemini's answers are judged by
the NVIDIA model on OpenRouter, and the other way round. It scores correctness (against the reference
answer) and faithfulness (against the evidence the answer cited), each 0 to 2.

Calibration: a person labels a fixed sample of development answers on the same two scales, without seeing
the judge's scores (eval/judge/items.json holds the sample, eval/judge/human_labels.json the labels).
Agreement is Cohen's kappa, plain and linearly weighted (the scale is ordered).
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import random
import re
from pathlib import Path

from eai.config import PROJECT_ROOT

JUDGE_DIR = PROJECT_ROOT / "eval" / "judge"
ITEMS = JUDGE_DIR / "items.json"
HUMAN = JUDGE_DIR / "human_labels.json"
JUDGED = JUDGE_DIR / "judge_labels.json"
PAGE = JUDGE_DIR / "label.html"
PROMPT = PROJECT_ROOT / "prompts" / "eval" / "judge.yaml"
SCALES = ("correctness", "faithfulness")
EVIDENCE_CHARS = 9000
JUDGE_TOKENS = 8000  # the NVIDIA model reasons before it answers, and that hidden text counts (free, slower)
_JSON = re.compile(r"\{.*\}", re.S)


# ------------------------------------------------------------------------------------------------- kappa

def cohen_kappa(a: list[int], b: list[int], weighted: bool = False, categories: tuple[int, ...] = (0, 1, 2)) -> float | None:
    """Cohen's kappa for two raters over the same items; weighted: linear weights for an ordered scale.
    None when it is undefined (no items, or both raters used one and the same category throughout)."""
    if len(a) != len(b):
        raise ValueError("Both raters must label the same items.")
    n, k = len(a), len(categories)
    if not n:
        return None
    idx = {c: i for i, c in enumerate(categories)}
    observed = [[0.0] * k for _ in range(k)]
    for x, y in zip(a, b, strict=True):
        observed[idx[x]][idx[y]] += 1 / n
    pa = [sum(row) for row in observed]
    pb = [sum(observed[i][j] for i in range(k)) for j in range(k)]

    def disagreement(i: int, j: int) -> float:
        return abs(i - j) / (k - 1) if weighted else float(i != j)

    d_observed = sum(disagreement(i, j) * observed[i][j] for i in range(k) for j in range(k))
    d_expected = sum(disagreement(i, j) * pa[i] * pb[j] for i in range(k) for j in range(k))
    return None if d_expected == 0 else round(1 - d_observed / d_expected, 3)


def agreement(human: dict[str, dict], judge: dict[str, dict]) -> dict:
    """Kappa per scale over the items both labelled."""
    both = sorted(set(human) & set(judge))
    out: dict = {"items": len(both)}
    for scale in SCALES:
        h = [int(human[i][scale]) for i in both]
        j = [int(judge[i][scale]) for i in both]
        out[scale] = {"kappa": cohen_kappa(h, j), "weighted_kappa": cohen_kappa(h, j, weighted=True),
                      "exact_agreement": round(sum(x == y for x, y in zip(h, j, strict=True)) / len(both), 3) if both else None,
                      "human_counts": [h.count(c) for c in (0, 1, 2)], "judge_counts": [j.count(c) for c in (0, 1, 2)]}
    return out


# ------------------------------------------------------------------------------------------------ judge

def family(served_by: list[str] | str) -> str:
    text = " ".join(served_by) if isinstance(served_by, list) else str(served_by)
    return "gemini" if "gemini" in text.lower() else "other"


def judge_entry(settings, answered_by: list[str]) -> str:
    """The chain entry of the judge: a pinned free model of another family than the answerer's."""
    import yaml

    # the configured chain as written in the file: EAI_LLM_CHAIN may have narrowed the answering chain to one
    # family for a run, and the judge must still come from the other
    written = yaml.safe_load((PROJECT_ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))["llm"]["models"]
    entries = [m for m in [*settings.llm.models, *written] if not m.endswith("openrouter/free")]
    gemini = next((m for m in entries if m.startswith("gemini:")), None)
    other = next((m for m in entries if m.startswith("openrouter:")), None)
    pick = other if family(answered_by) == "gemini" else gemini
    if pick is None:
        raise RuntimeError("No free model of another family is configured to judge these answers.")
    return pick


def make_judge(entry: str):
    from eai.llm.client import PROVIDERS_WITH_KEYS, make_member, parse_chain

    provider, model = parse_chain([entry])[0]
    key = os.environ.get(PROVIDERS_WITH_KEYS[provider], "").strip()
    if not key:
        raise RuntimeError(f"The judge ({entry}) needs {PROVIDERS_WITH_KEYS[provider]} in .env.")
    return make_member(provider, model, key)


def judge_messages(item: dict) -> list[dict]:
    from eai.agents.prompts import AgentPrompt

    evidence = "\n\n".join(f"[{n}] {t}" for n, t in enumerate(item.get("cited_text") or [], 1))[:EVIDENCE_CHARS]
    return [{"role": "system", "content": AgentPrompt.load(PROMPT).system()},
            {"role": "user", "content": f"Question: {item['question']}\n\nReference answer: {item['reference']}\n\n"
                                        f"Answer to grade:\n{item['text']}\n\n"
                                        f"Evidence the answer cited:\n{evidence or '(none)'}"}]


def parse_scores(reply: str) -> dict | None:
    m = _JSON.search(reply or "")
    if not m:
        return None
    try:
        raw = json.loads(m.group(0))
        scores = {s: int(raw[s]) for s in SCALES}
    except (ValueError, KeyError, TypeError):
        return None
    if any(v not in (0, 1, 2) for v in scores.values()):
        return None
    return {**scores, "why": str(raw.get("why", ""))[:300]}


async def judge_one(llm, item: dict, max_tokens: int = 2048) -> dict | None:
    """One answer's scores, or None when the judge gave nothing usable after one retry."""
    for _ in range(2):
        scores = parse_scores(await llm.complete(judge_messages(item), 0.0, max_tokens))
        if scores:
            return {**scores, "judge": (getattr(llm, "last_call", {}) or {}).get("served_by")}
    return None


def judge_items(settings, items: list[dict], out: Path, limit: int | None = None) -> dict:
    """Judge the items not yet judged in `out` (a JSON object: item key -> scores); stops when the judge's
    free quota runs out and keeps what it has."""
    import asyncio

    from eai.llm.client import LLMUnavailable

    done = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    todo = [i for i in items if i["key"] not in done][: limit or None]
    stopped = None

    async def go():
        nonlocal stopped
        judges: dict[str, object] = {}
        for item in todo:
            entry = judge_entry(settings, item.get("served_by") or [])
            llm = judges.setdefault(entry, make_judge(entry))
            try:
                scores = await judge_one(llm, item, max(JUDGE_TOKENS, settings.llm.max_tokens))
            except LLMUnavailable as exc:
                stopped = f"the judge is unavailable ({str(exc)[:160]}); continue later with the same command"
                return
            if not scores:
                print(f"{item['key']}: the judge gave no usable scores", flush=True)
            if scores:
                done[item["key"]] = {**scores, "judge_entry": entry}
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps(done, indent=1), encoding="utf-8", newline="\n")
                print(f"{item['key']}: correctness {scores['correctness']}, faithfulness {scores['faithfulness']}", flush=True)

    asyncio.run(go())
    return {"judged": len(done), "of": len(items), "stopped": stopped, "file": str(out)}


# ------------------------------------------------------------------------------- calibration sample and page

def run_items(rows: list[dict], cases: dict[str, dict]) -> list[dict]:
    return [{"key": f"{r['id']}:{r['arm']}:run{r['run']}", "id": r["id"], "arm": r["arm"], "kind": r["kind"],
             "question": cases[r["id"]]["question"], "reference": cases[r["id"]]["reference"],
             "text": r["text"], "cited_paths": r.get("cited_paths") or [], "cited_text": r.get("cited_text") or [],
             "served_by": r.get("served_by") or []} for r in rows]


def sample_items(items: list[dict], n: int = 30, seed: int = 5) -> list[dict]:
    """A fixed sample spread over the case kinds and arms: round-robin over (kind, arm) groups, seeded."""
    rng = random.Random(seed)
    groups: dict[tuple, list[dict]] = {}
    for item in sorted(items, key=lambda i: i["key"]):
        groups.setdefault((item["kind"], item["arm"]), []).append(item)
    for g in groups.values():
        rng.shuffle(g)
    picked: list[dict] = []
    while len(picked) < min(n, len(items)):
        for key in sorted(groups):
            if groups[key] and len(picked) < n:
                picked.append(groups[key].pop())
    rng.shuffle(picked)  # the labeller should not see the arms in a pattern
    return picked


_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Answer labelling</title>
<style>
:root { --bg:#f7f7f5; --card:#fff; --ink:#1c1c1a; --mute:#5f5f58; --line:#d9d9d2; --accent:#1f5fbf; --ok:#1d7a46; }
@media (prefers-color-scheme: dark) { :root { --bg:#17171a; --card:#212126; --ink:#ececec; --mute:#a3a3ab; --line:#3a3a42; --accent:#7fb0ff; --ok:#6fd39b; } }
* { box-sizing: border-box; } body { margin:0; background:var(--bg); color:var(--ink); font:16px/1.5 system-ui, sans-serif; }
main { max-width: 860px; margin: 0 auto; padding: 16px; }
h1 { font-size: 1.4rem; } h2 { font-size: 1.05rem; margin: 0 0 6px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px 16px; margin:14px 0; }
.card.done { border-left: 5px solid var(--ok); }
.label { color:var(--mute); font-size:.8rem; text-transform:uppercase; letter-spacing:.04em; margin-top:10px; }
pre { white-space: pre-wrap; overflow-wrap:anywhere; font: 14px/1.45 ui-monospace, Consolas, monospace; margin:4px 0; }
details { margin-top:8px; } summary { cursor:pointer; color:var(--accent); }
fieldset { border:0; padding:0; margin:10px 0 0; } legend { font-weight:600; padding:0; }
label.opt { display:block; padding:5px 0; }
#bar { position:sticky; top:0; background:var(--bg); padding:10px 0; border-bottom:1px solid var(--line); display:flex; gap:12px; align-items:center; flex-wrap:wrap; z-index:1; }
button { font:inherit; padding:8px 14px; border-radius:8px; border:1px solid var(--accent); background:var(--accent); color:#fff; cursor:pointer; }
button:disabled { opacity:.5; cursor:not-allowed; }
</style></head><body><main>
<h1>Label __N__ answers</h1>
<p>For each answer, give two scores. Judge facts, names and numbers only, never style or length.
Your choices are saved in this browser as you go. When all are labelled, press <b>Download labels</b>
and save the file as <code>eval/judge/human_labels.json</code> in the project folder.</p>
<div class="card"><h2>Correctness (against the reference answer)</h2>
<b>2</b> states the reference's main facts, no wrong claim &middot; <b>1</b> partly right: a main fact is missing or a minor claim is wrong &middot;
<b>0</b> wrong or empty, or it refuses although the reference answers, or it invents an answer although the reference says the sources do not hold it.
<h2 style="margin-top:10px">Faithfulness (against the evidence the answer cited)</h2>
<b>2</b> every factual claim is stated or directly shown by the cited evidence (an answer that only says something was not found also scores 2) &middot;
<b>1</b> most claims are supported, at least one is not &middot; <b>0</b> the main claims are not supported, or claims are made with no evidence cited.</div>
<div id="bar"><span id="count"></span><button id="save" disabled>Download labels</button></div>
<div id="items"></div>
<script>
const ITEMS = __ITEMS__;
const SAMPLE_ID = "__SAMPLE_ID__";
const KEY = "eai-phase5-labels-__HASH__";
let labels = {};
try { labels = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch (e) {}
const root = document.getElementById("items");
function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }
function scale(item, name, texts) {
  const fs = el("fieldset"); fs.appendChild(el("legend", "", name[0].toUpperCase() + name.slice(1)));
  [2, 1, 0].forEach(v => {
    const l = el("label", "opt"); const r = document.createElement("input");
    r.type = "radio"; r.name = item.key + name; r.value = v;
    r.checked = labels[item.key] && labels[item.key][name] === v;
    r.addEventListener("change", () => { labels[item.key] = Object.assign({}, labels[item.key], {[name]: v}); store(); });
    l.appendChild(r); l.appendChild(document.createTextNode(" " + v + ": " + texts[v])); fs.appendChild(l);
  });
  return fs;
}
ITEMS.forEach((item, n) => {
  const c = el("div", "card"); c.id = "card-" + n;
  c.appendChild(el("h2", "", (n + 1) + ". " + item.question));
  c.appendChild(el("div", "label", "Reference answer")); c.appendChild(el("pre", "", item.reference));
  c.appendChild(el("div", "label", "Answer to grade")); c.appendChild(el("pre", "", item.text || "(empty)"));
  const d = el("details"); d.appendChild(el("summary", "", "Evidence the answer cited (" + item.cited_text.length + ")"));
  item.cited_text.forEach((t, i) => { d.appendChild(el("div", "label", (item.cited_paths[i] || "evidence") )); d.appendChild(el("pre", "", t)); });
  if (!item.cited_text.length) d.appendChild(el("pre", "", "(none)"));
  c.appendChild(d);
  c.appendChild(scale(item, "correctness", {2: "right", 1: "partly right", 0: "wrong"}));
  c.appendChild(scale(item, "faithfulness", {2: "all claims supported", 1: "some unsupported", 0: "not supported"}));
  root.appendChild(c);
});
function complete(k) { const l = labels[k]; return l && l.correctness !== undefined && l.faithfulness !== undefined; }
function store() {
  try { localStorage.setItem(KEY, JSON.stringify(labels)); } catch (e) {}
  let done = 0;
  ITEMS.forEach((item, n) => { const ok = complete(item.key); done += ok ? 1 : 0; document.getElementById("card-" + n).classList.toggle("done", !!ok); });
  document.getElementById("count").textContent = done + " of " + ITEMS.length + " labelled";
  document.getElementById("save").disabled = done < ITEMS.length;
}
document.getElementById("save").addEventListener("click", () => {
  const out = {}; ITEMS.forEach(i => { out[i.key] = labels[i.key]; });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify({sample_id: SAMPLE_ID, labels: out}, null, 1)], {type: "application/json"}));
  a.download = "human_labels.json"; a.click();
});
store();
</script></main></body></html>
"""


def _sample_id(items: list[dict]) -> str:
    """Identify the exact sample, including the order used to assign neutral item numbers."""
    return hashlib.sha256(json.dumps(items, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def write_page(items: list[dict], path: Path = PAGE) -> Path:
    """The labelling page: the sampled answers without their arm, model or the judge's scores."""
    shown = [{k: i[k] for k in ("key", "question", "reference", "text", "cited_paths", "cited_text")} for i in items]
    for n, s in enumerate(shown):  # the key names the arm; the page gets a neutral one, mapped back on import
        s["key"] = f"item-{n + 1:02d}"
    blob = json.dumps(shown, ensure_ascii=False).replace("</", "<\\/")
    page = (_PAGE.replace("__N__", str(len(shown)))
            .replace("__HASH__", hashlib.sha256(blob.encode()).hexdigest()[:10])
            .replace("__SAMPLE_ID__", _sample_id(items)).replace("__ITEMS__", blob))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page, encoding="utf-8", newline="\n")
    return path


def human_labels(items: list[dict], path: Path = HUMAN) -> dict[str, dict]:
    """Import scores keyed by their neutral item numbers. Older flat exports remain readable."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("The labels file must contain a JSON object.")
    sample_bound = "sample_id" in raw or "labels" in raw
    if sample_bound:
        if raw.get("sample_id") != _sample_id(items):
            raise ValueError("The labels belong to a different sample. Download them from the current labelling page.")
        raw = raw.get("labels")
        if not isinstance(raw, dict):
            raise ValueError("The export must contain a labels object.")
    item_keys = {f"item-{n:02d}": item["key"] for n, item in enumerate(items, 1)}
    if unknown := raw.keys() - item_keys.keys():
        raise ValueError(f"Unknown item numbers in labels: {', '.join(sorted(unknown))}.")
    out = {}
    for number, label in raw.items():
        if not isinstance(label, dict):
            raise ValueError(f"{number}: expected a score object.")
        scores = {scale: label[scale] for scale in SCALES if scale in label}
        for scale, value in scores.items():
            if type(value) is not int or value not in (0, 1, 2):
                raise ValueError(f"{number}: {scale} must be the integer 0, 1, or 2.")
        if len(scores) == len(SCALES):
            out[item_keys[number]] = scores
    if sample_bound and len(out) != len(items):
        raise ValueError(f"The export has scores for {len(out)} of {len(items)} items. Score both scales on every item.")
    return out


def run_calibration(*, items_path: Path, label_path: Path, judge_path: Path, report_path: Path) -> int:
    """Compare a saved export with existing judge scores without calling a model."""
    if not label_path.exists():
        print(f"No labels yet: open {PAGE}, label the answers and save the download as {label_path}.")
        return 2
    items = json.loads(items_path.read_text(encoding="utf-8"))
    try:
        human = human_labels(items, label_path)
    except (OSError, ValueError) as exc:
        print(f"Could not read labels from {label_path}: {exc}")
        return 2
    judged = json.loads(judge_path.read_text(encoding="utf-8")) if judge_path.exists() else {}
    comparison = agreement(human, judged)
    if not comparison["items"]:
        print("There are no items with both human and judge scores. Check the label files before calculating agreement.")
        return 2
    report = {"sample": len(items), "human_labelled": len(human), "judge_labelled": len(judged), **comparison}
    report_path.write_text(json.dumps(report, indent=1), encoding="utf-8", newline="\n")
    print(json.dumps(report, indent=1))
    print(f"Written to {report_path}")
    return 0


__all__ = [
    "agreement", "cohen_kappa", "human_labels", "judge_items", "run_calibration",
    "run_items", "sample_items", "write_page", "html",
]
