#!/usr/bin/env python3
"""生成本地术语重跑对比看板。默认不附工作簿，明细仍含译文、原文片段和备注。"""
import argparse
import base64
import html
import json
import math
import mimetypes
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOGO = ROOT / "assets" / "logo.jpeg"

MIME = {".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xls": "application/vnd.ms-excel", ".csv": "text/csv"}


def read_rows(path):
    df = pd.read_excel(path)
    if "term" not in df.columns:
        raise ValueError(f"缺少 term 列：{Path(path).name}")
    df = df.where(pd.notna(df), None)
    return df


def norm(value):
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def as_float(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def row_identity(row):
    """Use the source Key/original text with the extracted term as a stable join key."""
    term = norm(row.get("term"))
    source_key = norm(row.get("source_key"))
    source_text = norm(row.get("source_text"))
    if source_key and term:
        return ("key", source_key, term)
    if source_text and term:
        return ("source", source_text, term)
    return ("term", term)


def index_by_identity(df):
    out = {}
    for row in df.to_dict("records"):
        identity = row_identity(row)
        if identity[-1] and identity not in out:
            out[identity] = row
    return out


def group_by_term(df):
    out = {}
    for row in df.to_dict("records"):
        term = norm(row.get("term"))
        if term:
            out.setdefault(term, []).append(row)
    return out


def unique_values(rows, field):
    values = []
    for row in rows:
        value = norm(row.get(field))
        if value and value not in values:
            values.append(value)
    return values


def join_values(rows, field):
    return "；".join(unique_values(rows, field))


def file_entry(path, label, group, download_name=None):
    path = Path(path)
    data = path.read_bytes()
    mime = MIME.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return {
        "group": group,
        "label": label,
        "name": path.name,
        "download_name": download_name or path.name,
        "size": f"{len(data) / 1024:.1f} KB",
        "href": f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}",
    }


def dist(rows, field):
    counts = {}
    for row in rows:
        key = norm(row.get(field)) or "（空）"
        counts[key] = counts.get(key, 0) + 1
    return counts


def merge_dist(old_counts, new_counts):
    keys = sorted(set(old_counts) | set(new_counts), key=lambda k: (-max(old_counts.get(k, 0), new_counts.get(k, 0)), k))
    return [{"key": k, "old": old_counts.get(k, 0), "new": new_counts.get(k, 0)} for k in keys]


def source_row_count(path):
    if not path:
        return None
    try:
        return len(pd.read_excel(path))
    except Exception:
        return None


def build_payload(args):
    old_df = read_rows(args.old_results)
    new_df = read_rows(args.new_results)
    old_map, new_map = index_by_identity(old_df), index_by_identity(new_df)
    old_rows_by_term, new_rows_by_term = group_by_term(old_df), group_by_term(new_df)
    old_term_set = {norm(value) for value in old_df["term"] if norm(value)}
    new_term_set = {norm(value) for value in new_df["term"] if norm(value)}
    common_term_set = old_term_set & new_term_set

    row_added_terms = [identity for identity in new_map if identity not in old_map]
    row_removed_terms = [identity for identity in old_map if identity not in new_map]
    row_common_terms = [identity for identity in new_map if identity in old_map]

    def term_view(term, old_rows, new_rows):
        source_rows = new_rows or old_rows
        source_row = source_rows[0] if source_rows else {}
        old_translations = join_values(old_rows, "translation")
        new_translations = join_values(new_rows, "translation")
        old_ref_sim = next((as_float(row.get("ref_sim")) for row in old_rows if row.get("ref_sim") is not None), None)
        new_ref_sim = next((as_float(row.get("ref_sim")) for row in new_rows if row.get("ref_sim") is not None), None)
        return {
            "term": term,
            "category": join_values(new_rows, "category") or join_values(old_rows, "category"),
            "old_category": join_values(old_rows, "category"),
            "new_category": join_values(new_rows, "category"),
            "old_translation": old_translations,
            "new_translation": new_translations,
            "old_match": join_values(old_rows, "match_type"),
            "new_match": join_values(new_rows, "match_type"),
            "note": join_values(new_rows, "note"),
            "source_text": join_values(source_rows, "source_text"),
            "source_key": join_values(source_rows, "source_key"),
            "ref_term": join_values(new_rows, "ref_term") or join_values(old_rows, "ref_term"),
            "ref_trans": join_values(new_rows, "ref_trans") or join_values(old_rows, "ref_trans"),
            "ref_sim": new_ref_sim if new_ref_sim is not None else old_ref_sim,
        }

    added_term_names = sorted(new_term_set - old_term_set)
    removed_term_names = sorted(old_term_set - new_term_set)
    common_term_names = sorted(common_term_set)
    added = [term_view(term, [], new_rows_by_term[term]) for term in added_term_names]
    removed = [term_view(term, old_rows_by_term[term], []) for term in removed_term_names]
    changed, same = [], []
    for term in common_term_names:
        view = term_view(term, old_rows_by_term[term], new_rows_by_term[term])
        old_trans = set(unique_values(old_rows_by_term[term], "translation"))
        new_trans = set(unique_values(new_rows_by_term[term], "translation"))
        (changed if old_trans != new_trans else same).append(view)
    category_changed = [v for v in changed + same if v["old_category"] != v["new_category"]]

    row_changed_count = 0
    for identity in row_common_terms:
        old_row, new_row = old_map[identity], new_map[identity]
        if norm(old_row.get("translation")) != norm(new_row.get("translation")):
            row_changed_count += 1
    row_same_count = len(row_common_terms) - row_changed_count

    old_exact = sum(1 for r in old_map.values() if norm(r.get("match_type")) == "exact")
    new_exact = sum(1 for r in new_map.values() if norm(r.get("match_type")) == "exact")
    old_ai = sum(1 for r in old_map.values() if norm(r.get("match_type")) == "llm_translated")
    new_ai = sum(1 for r in new_map.values() if norm(r.get("match_type")) == "llm_translated")
    notes = [v for v in (added + changed + same) if v["note"]]

    files = []
    if args.embed_files:
        if args.source:
            files.append(file_entry(args.source, "输入 · 源文件", "input"))
        if args.glossary:
            files.append(file_entry(args.glossary, "输入 · 参考术语表", "input"))
        files.append(file_entry(args.old_results, "旧 · results.xlsx", "output", f"旧_{Path(args.old_results).name}"))
        if args.old_template:
            files.append(file_entry(args.old_template, "旧 · 候选术语标注表", "output", f"旧_{Path(args.old_template).name}"))
        files.append(file_entry(args.new_results, "新 · results.xlsx", "output", f"新_{Path(args.new_results).name}"))
        if args.new_template:
            files.append(file_entry(args.new_template, "新 · 候选术语标注表", "output", f"新_{Path(args.new_template).name}"))

    source_rows = source_row_count(args.source)
    glossary_rows = source_row_count(args.glossary)
    token_stats = None
    if args.token_stats:
        token_stats = json.loads(Path(args.token_stats).read_text(encoding="utf-8"))

    return {
        "meta": {
            "title": args.title,
            "subtitle": args.subtitle,
            "project": args.project,
            "profile": args.profile,
            "langpair": args.langpair,
            "extract_mode": args.extract_mode,
            "model": args.model,
            "old_run": args.old_run_label,
            "new_run": args.new_run_label,
            "old_results_name": Path(args.old_results).name,
            "new_results_name": Path(args.new_results).name,
            "source_name": Path(args.source).name if args.source else "",
            "glossary_name": Path(args.glossary).name if args.glossary else "",
            "source_rows": source_rows,
            "glossary_rows": glossary_rows,

            "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        },
        "files": files,
        "tokens": token_stats,
        "kpi": {
            "old_total": len(old_map), "new_total": len(new_map),
            "common": len(row_common_terms), "added": len(row_added_terms), "removed": len(row_removed_terms),
            "changed": row_changed_count, "same": row_same_count,
            "term_changed": len(changed), "term_same": len(same),
            "category_changed": len(category_changed),
            "old_exact": old_exact, "new_exact": new_exact, "old_ai": old_ai, "new_ai": new_ai,
            "notes": len(notes),
            "old_categories": len(dist(old_map.values(), "category")),
            "new_categories": len(dist(new_map.values(), "category")),
            "old_unique_terms": len(old_term_set),
            "new_unique_terms": len(new_term_set),
            "common_unique_terms": len(common_term_set),
            "added_unique_terms": len(new_term_set - old_term_set),
            "removed_unique_terms": len(old_term_set - new_term_set),
        },
        "category_dist": merge_dist(dist(old_map.values(), "category"), dist(new_map.values(), "category")),
        "match_dist": merge_dist(dist(old_map.values(), "match_type"), dist(new_map.values(), "match_type")),
        "columns": {"old": [str(c) for c in old_df.columns], "new": [str(c) for c in new_df.columns]},
        "tabs": {"added": added, "removed": removed, "changed": changed, "same": same,
                 "all": sorted(added + removed + changed + same, key=lambda r: r["term"])},
    }


HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="__LOGO__">
<title>__TITLE__</title>
<style>
  :root{
    --green:#2f6f4e; --green-2:#7cb342; --blue:#5b8fd6; --ink:#172331;
    --muted:#64748b; --line:#e2e8f0; --bg:#f6f8fa; --card:#ffffff;
    --add:#e8f5e9; --add-ink:#1b5e20; --del:#fdecea; --del-ink:#a3261b; --warn:#fff4e5; --warn-ink:#9a5b00;
  }
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--ink);
    font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif}
  .wrap{max-width:1240px;margin:0 auto;padding:24px 20px 64px}
  header{display:flex;gap:16px;align-items:center;padding:18px 20px;background:var(--card);
    border:1px solid var(--line);border-radius:16px;box-shadow:0 1px 2px rgba(16,24,40,.04)}
  header img{width:66px;height:66px;border-radius:14px;object-fit:cover;flex:none}
  h1{margin:0;font-size:21px;letter-spacing:.2px}
  .sub{color:var(--muted);font-size:13px;margin-top:3px}
  .badges{margin-top:7px;display:flex;flex-wrap:wrap;gap:6px}
  .badge{font-size:12px;padding:2px 9px;border-radius:999px;background:#eef4f0;color:var(--green);border:1px solid #d8e6de}
  .badge.blue{background:#eef3fb;color:#2b5f9e;border-color:#d5e2f5}
  h2{font-size:15px;margin:30px 0 12px;padding-left:10px;border-left:3px solid var(--green-2)}
  .grid{display:grid;gap:12px}
  .files{grid-template-columns:repeat(auto-fit,minmax(300px,1fr))}
  .card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px}
  .card h3{margin:0 0 10px;font-size:13px;color:var(--muted);font-weight:600;letter-spacing:.3px}
  .btn{display:flex;justify-content:space-between;align-items:center;gap:10px;text-decoration:none;
    color:var(--ink);background:#f8fafc;border:1px solid var(--line);border-radius:10px;
    padding:10px 12px;margin-bottom:8px;transition:.15s}
  .btn:hover{border-color:var(--green-2);background:#f2f8f4;transform:translateY(-1px)}
  .btn b{font-weight:600;font-size:13px}
  .btn span{color:var(--muted);font-size:12px;white-space:nowrap}
  .kpis{grid-template-columns:repeat(auto-fit,minmax(168px,1fr))}
  .kpi{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px}
  .kpi .k{font-size:12px;color:var(--muted)}
  .kpi .v{font-size:24px;font-weight:650;margin-top:4px}
  .kpi .d{font-size:12px;color:var(--muted);margin-top:2px}
  .up{color:var(--green)} .down{color:#a3261b} .flat{color:var(--muted)}
  table{width:100%;border-collapse:collapse;font-size:13px}
  th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top}
  th{background:#f1f5f9;font-weight:600;position:sticky;top:0;z-index:1;white-space:nowrap;cursor:pointer}
  tbody tr:hover{background:#fafcfe}
  .scroll{max-height:560px;overflow:auto;border:1px solid var(--line);border-radius:12px;background:var(--card)}
  .chip{display:inline-block;font-size:12px;padding:1px 8px;border-radius:999px;background:#eef2f7;color:#475569;white-space:nowrap}
  .chip.add{background:var(--add);color:var(--add-ink)}
  .chip.del{background:var(--del);color:var(--del-ink)}
  .chip.warn{background:var(--warn);color:var(--warn-ink)}
  .mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px}
  .bar-row{display:grid;grid-template-columns:150px 1fr;gap:10px;align-items:center;margin-bottom:7px}
  .bar-label{font-size:12px;color:var(--muted);text-align:right;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .bars{display:flex;flex-direction:column;gap:3px}
  .bar{height:13px;border-radius:4px;min-width:2px;position:relative}
  .bar.old{background:#c9d6e4} .bar.new{background:var(--green-2)}
  .bar.single{background:#7cb342}
  .bar.single.muted{background:#9fb1c5}
  .bar.single.warn{background:#d99b35}
  .bar.single.danger{background:#c96a6a}
  .bar em{position:absolute;right:6px;top:-4px;font-style:normal;font-size:11px;color:#334155}
  .tabs{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px;align-items:center}
  .tab{cursor:pointer;border:1px solid var(--line);background:var(--card);border-radius:999px;padding:5px 14px;font-size:13px}
  .tab.on{background:var(--green);border-color:var(--green);color:#fff}
  input[type=search]{flex:1;min-width:200px;padding:8px 12px;border:1px solid var(--line);border-radius:10px;font-size:13px;background:var(--card)}
  .kv{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:8px 20px}
  .kv div{display:flex;gap:10px;border-bottom:1px dashed var(--line);padding:6px 0}
  .kv b{flex:none;width:96px;color:var(--muted);font-weight:500;font-size:13px}
  .kv span{font-size:13px;word-break:break-all}
  .legend{display:flex;gap:14px;font-size:12px;color:var(--muted);margin-bottom:10px;align-items:center}
  .dot{width:10px;height:10px;border-radius:3px;display:inline-block;margin-right:5px}
  .scroll{overflow-x:auto}
  #tbl{min-width:760px}
  footer{margin-top:34px;color:var(--muted);font-size:12px;text-align:center}
  @media (max-width:640px){
    .wrap{padding:14px 12px 48px}
    header{flex-direction:column;align-items:flex-start}
    h1{font-size:18px;line-height:1.35}
    .files{grid-template-columns:1fr}
    .kpis{grid-template-columns:repeat(2,minmax(0,1fr))}
    .kpi{padding:12px}
    .kpi .v{font-size:21px}
    .bar-row{grid-template-columns:94px minmax(0,1fr);gap:8px}
    .bar-label{font-size:11px}
    .bar em{right:4px;font-size:10px}
    .legend{gap:8px;flex-wrap:wrap}
    .kv{grid-template-columns:1fr;gap:4px 12px}
    .kv b{width:76px}
    .tabs{gap:6px}
    .tab{padding:5px 10px;font-size:12px}
    th,td{padding:7px 8px}
  }
  @media (max-width:420px){
    .wrap{padding-left:9px;padding-right:9px}
    .kpi .v{font-size:20px}
    .bar-row{grid-template-columns:84px minmax(0,1fr)}
    .bar-label{font-size:10px}
  }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <img src="__LOGO__" alt="Langlobal">
    <div>
      <h1>__TITLE__</h1>
      <div class="sub">__SUBTITLE__</div>
      <div class="badges" id="badges"></div>
    </div>
  </header>

  <h2>运行参数</h2>
  <div class="card"><div class="kv" id="meta"></div></div>

  <div class="sub">仅限授权查看 · 本页含术语和原文片段</div>
  <h2>文件下载</h2>
  <div class="grid files" id="files"></div>

  <h2>核心结果</h2>
  <div class="grid kpis" id="kpis"></div>

  <h2>辅助统计图表</h2>
  <div class="grid files">
    <div class="card">
      <h3>术语集合对比（按术语名去重）</h3>
      <div id="termChart"></div>
    </div>
    <div class="card">
      <h3>重合术语拆分（按术语名去重）</h3>
      <div id="termDiffChart"></div>
    </div>
    <div class="card">
      <h3>来源行差异（用于排查绑定变化）</h3>
      <div class="legend"><span><i class="dot" style="background:#c9d6e4"></i>旧结果</span><span><i class="dot" style="background:#7cb342"></i>新结果</span></div>
      <div id="diffChart"></div>
    </div>
    <div class="card">
      <h3>分类分布（旧 / 新）</h3>
      <div class="legend"><span><i class="dot" style="background:#c9d6e4"></i>旧结果</span><span><i class="dot" style="background:#7cb342"></i>新结果</span></div>
      <div id="catChart"></div>
    </div>
    <div class="card">
      <h3>译文来源分布（旧 / 新）</h3>
      <div class="legend"><span><i class="dot" style="background:#c9d6e4"></i>旧结果</span><span><i class="dot" style="background:#7cb342"></i>新结果</span></div>
      <div id="matchChart"></div>
    </div>
    <div class="card" id="tokenCard">
      <h3>Token 消耗（可比提取）</h3>
      <div class="legend"><span><i class="dot" style="background:#c9d6e4"></i>旧结果</span><span><i class="dot" style="background:#7cb342"></i>新结果</span></div>
      <div id="tokenChart"></div>
      <div class="sub" id="tokenNote" style="margin-top:8px"></div>
    </div>
  </div>

  <h2>输出结构变化</h2>
  <div class="card"><div class="kv" id="schema"></div></div>

  <h2>差异清单</h2>
  <div class="sub" style="margin:-4px 0 10px">清单按术语名去重，与上方核心结果和术语集合图表一致；来源行绑定变化请看“来源行差异”图表。</div>
  <div class="tabs" id="tabs"></div>
  <div class="tabs"><input type="search" id="q" placeholder="搜索术语 / 译文 / 原文（支持正则）…"></div>
  <div class="scroll"><table id="tbl"><thead></thead><tbody></tbody></table></div>
  <div class="sub" id="tblInfo" style="margin-top:8px"></div>

  <footer>由 scripts/build_run_diff_dashboard.py 生成 · __GENERATED__</footer>
</div>

<script>
const DATA = __DATA__;

const COLUMNS = {
  added:   [["term","术语"],["category","分类"],["new_translation","新译文"],["new_match","来源"],["source_text","原文片段"],["source_key","Key"]],
  removed: [["term","术语"],["category","分类"],["old_translation","旧译文"],["old_match","来源"],["source_text","原文片段"],["source_key","Key"]],
  changed: [["term","术语"],["category","分类"],["old_translation","旧译文"],["new_translation","新译文"],["old_match","旧来源"],["new_match","新来源"],["note","备注"],["source_text","原文片段"]],
  same:    [["term","术语"],["category","分类"],["new_translation","译文"],["new_match","来源"],["note","备注"],["source_text","原文片段"]],
  all:     [["term","术语"],["category","分类"],["old_translation","旧译文"],["new_translation","新译文"],["old_match","旧来源"],["new_match","新来源"],["note","备注"]]
};
const TAB_LABEL = {added:"新版新增术语", removed:"旧版丢失术语", changed:"重合·译文变更", same:"重合·译文一致", all:"全量术语"};

function el(tag, cls, text){const n=document.createElement(tag); if(cls)n.className=cls; if(text!==undefined)n.textContent=text; return n;}

function renderBadges(){
  const m=DATA.meta, box=document.getElementById("badges");
  [["提取模式：" + m.extract_mode, ""],["语言对：" + m.langpair,"blue"],["项目规则：" + m.profile,"blue"],
   ["模型：" + m.model,""],["新旧结果：" + m.old_run + " → " + m.new_run,"blue"]].forEach(([t,c])=>{
    if(t.endsWith("：")||t.includes("：null")||t.includes("： ")) return;
    box.appendChild(el("span","badge "+c,t));
  });
}

function renderMeta(){
  const m=DATA.meta, box=document.getElementById("meta");
  const rows=[["标题",m.title],["项目",m.project],["Profile",m.profile],["语言对",m.langpair],["提取模式",m.extract_mode],
    ["模型",m.model],["旧运行",m.old_run],["新运行",m.new_run],
    ["输入源文件",m.source_name + (m.source_rows!==null?"（"+m.source_rows+" 行）":"")],
    ["参考术语表",m.glossary_name + (m.glossary_rows!==null?"（"+m.glossary_rows+" 条）":"")],
  ];
  rows.forEach(([k,v])=>{
    if(!v) return;
    const d=el("div"); d.appendChild(el("b",null,k));
    const s=el("span", null, v); d.appendChild(s); box.appendChild(d);
  });
}

function renderFiles(){
  const box=document.getElementById("files");
  if(!DATA.files.length){box.previousElementSibling.hidden=true;box.hidden=true;return;}
  const groups=[["input","输入文件（本轮重跑所用）"],["output","输出文件（两次运行结果）"]];
  groups.forEach(([g,title])=>{
    if(!DATA.files.some(f=>f.group===g)) return;
    const card=el("div","card"); card.appendChild(el("h3",null,title));
    DATA.files.filter(f=>f.group===g).forEach(f=>{
      const a=el("a","btn"); a.href=f.href; a.setAttribute("download",f.download_name || f.name);
      a.appendChild(el("b",null,f.label)); a.appendChild(el("span",null,f.size));
      card.appendChild(a);
    });
    box.appendChild(card);
  });
}

function renderKpis(){
  const k=DATA.kpi, box=document.getElementById("kpis");
  const items=[
    ["新提取术语",k.new_unique_terms,"按术语名去重","up"],
    ["旧提取术语",k.old_unique_terms,"按术语名去重",""],
    ["重合术语",k.common_unique_terms,"新旧术语名交集",""],
    ["丢失术语",k.removed_unique_terms,"旧有、新无",k.removed_unique_terms?"down":""]
  ];
  items.forEach(([label,value,desc,cls])=>{
    const c=el("div","kpi"); c.appendChild(el("div","k",label));
    const v=el("div","v "+(cls||"")); v.innerHTML=String(value); c.appendChild(v);
    const d=el("div","d"); d.innerHTML=desc; c.appendChild(d); box.appendChild(c);
  });
}

function renderTokens(){
  const t=DATA.tokens, box=document.getElementById("tokenChart"), note=document.getElementById("tokenNote");
  if(!t){
    document.getElementById("tokenCard")?.remove();
    return;
  }
  const old=t.old.extraction||{}, current=t.new.extraction||{};
  renderChart("tokenChart", [
    {key:"总 Tokens", old:old.total||0, new:current.total||0},
    {key:"Prompt Tokens", old:old.prompt||0, new:current.prompt||0},
    {key:"Completion Tokens", old:old.completion||0, new:current.completion||0}
  ]);
  note.textContent=t.note||"";
}

function renderValueChart(target, rows){
  const box=document.getElementById(target);
  const max=Math.max(1,...rows.map(r=>r.value));
  rows.forEach(r=>{
    const row=el("div","bar-row"); row.appendChild(el("div","bar-label",r.key));
    const bars=el("div","bars");
    const b=el("div","bar single "+(r.cls||"")); b.style.width=(r.value/max*100)+"%";
    const em=el("em",null,String(r.value)); b.appendChild(em); bars.appendChild(b);
    row.appendChild(bars); box.appendChild(row);
  });
}

function renderSummaryCharts(){
  const k=DATA.kpi;
  renderValueChart("termChart", [
    {key:"旧提取术语", value:k.old_unique_terms, cls:"muted"},
    {key:"新提取术语", value:k.new_unique_terms},
    {key:"重合术语", value:k.common_unique_terms, cls:"warn"},
    {key:"丢失术语", value:k.removed_unique_terms, cls:"danger"},
    {key:"新版新增", value:k.added_unique_terms}
  ]);
  renderValueChart("termDiffChart", [
    {key:"译文变更", value:k.term_changed, cls:"warn"},
    {key:"译文一致", value:k.term_same, cls:"muted"}
  ]);
  renderChart("diffChart", [
    {key:"共有来源行", old:k.common, new:k.common},
    {key:"来源行丢失", old:k.removed, new:0},
    {key:"来源行新增", old:0, new:k.added},
    {key:"译文变更", old:k.changed, new:k.changed}
  ]);
}

function renderChart(target, rows){
  const box=document.getElementById(target);
  const max=Math.max(1,...rows.map(r=>Math.max(r.old,r.new)));
  rows.slice(0,18).forEach(r=>{
    const row=el("div","bar-row"); row.appendChild(el("div","bar-label",r.key));
    const bars=el("div","bars");
    [["old",r.old],["new",r.new]].forEach(([cls,v])=>{
      const b=el("div","bar "+cls); b.style.width=(v/max*100)+"%";
      const em=el("em",null,String(v)); b.appendChild(em); bars.appendChild(b);
    });
    row.appendChild(bars); box.appendChild(row);
  });
  if(rows.length>18) box.appendChild(el("div","sub","仅显示前 18 项，完整数据见差异清单"));
}

let currentTab="added";
let query="";
let sortKey=null, sortAsc=true;

function matches(row){
  if(!query) return true;
  try{
    const re=new RegExp(query,"i");
    return Object.values(row).some(v=>re.test(String(v===null?"":v)));
  }catch(e){ return JSON.stringify(row).toLowerCase().includes(query.toLowerCase()); }
}

function renderTable(){
  const cols=COLUMNS[currentTab];
  let rows=DATA.tabs[currentTab].filter(matches);
  if(sortKey){ rows=rows.slice().sort((a,b)=>{
    const x=String(a[sortKey]??""), y=String(b[sortKey]??"");
    return (x>y?1:x<y?-1:0)*(sortAsc?1:-1); }); }
  const thead=document.querySelector("#tbl thead"); thead.innerHTML="";
  const tr=el("tr");
  cols.forEach(([key,label])=>{ const th=el("th",null,label);
    th.onclick=()=>{ if(sortKey===key) sortAsc=!sortAsc; else {sortKey=key; sortAsc=true;} renderTable(); };
    tr.appendChild(th); });
  thead.appendChild(tr);
  const tbody=document.querySelector("#tbl tbody"); tbody.innerHTML="";
  rows.forEach(r=>{
    const t=el("tr");
    cols.forEach(([key])=>{
      const td=el("td");
      const v=r[key];
      if(key==="source_text"){ td.textContent=String(v||"").slice(0,110); td.title=String(v||""); }
      else if(key==="note"){ if(v) td.appendChild(el("span","chip warn",String(v).slice(0,60))); }
      else if(key==="source_key"){ td.appendChild(el("span","mono",String(v||""))); }
      else if(key==="new_match"||key==="old_match"){ td.appendChild(el("span","chip",String(v||"—"))); }
      else td.textContent=String(v===null||v===undefined?"":v);
      t.appendChild(td);
    });
    tbody.appendChild(t);
  });
  document.getElementById("tblInfo").textContent =
    TAB_LABEL[currentTab] + "：" + rows.length + " 条" + (query?"（已过滤）":"") + (sortKey?"　排序："+sortKey+(sortAsc?" ↑":" ↓"):"");
}

function renderTabs(){
  const box=document.getElementById("tabs");
  box.innerHTML="";
  ["added","removed","changed","same","all"].forEach(key=>{
    const b=el("div","tab"+(key===currentTab?" on":""), TAB_LABEL[key]+" ("+DATA.tabs[key].length+")");
    b.onclick=()=>{ currentTab=key; sortKey=null; renderTabs(); renderTable(); };
    box.appendChild(b);
  });
}

function renderSchema(){
  const box=document.getElementById("schema");
  const oldSet=new Set(DATA.columns.old);
  const addedCols=DATA.columns.new.filter(c=>!oldSet.has(c));
  const sameCols=DATA.columns.new.filter(c=>oldSet.has(c));
  const rows=[["旧结果列（"+DATA.columns.old.length+"）",DATA.columns.old.join(" · ")],
              ["新结果列（"+DATA.columns.new.length+"）",DATA.columns.new.join(" · ")],
              ["新增列（"+addedCols.length+"）",addedCols.length?addedCols.join(" · "):"无"],
              ["沿用列（"+sameCols.length+"）",sameCols.join(" · ")]];
  rows.forEach(([k,v])=>{ const d=el("div"); d.appendChild(el("b",null,k));
    const s=el("span", k.startsWith("复现")?"mono":null, v); d.appendChild(s); box.appendChild(d); });
}

renderBadges(); renderMeta(); renderFiles(); renderKpis(); renderSummaryCharts(); renderTokens();
renderChart("catChart", DATA.category_dist);
renderChart("matchChart", DATA.match_dist);
renderSchema(); renderTabs(); renderTable();
document.getElementById("q").addEventListener("input", e=>{ query=e.target.value.trim(); renderTable(); });
</script>
</body>
</html>
"""


def render(args):
    payload = build_payload(args)
    logo_bytes = Path(args.logo).read_bytes()
    logo_mime = mimetypes.guess_type(args.logo)[0] or "image/jpeg"
    logo_uri = f"data:{logo_mime};base64,{base64.b64encode(logo_bytes).decode('ascii')}"
    data_json = json.dumps(payload, ensure_ascii=False, allow_nan=False, default=str).replace("</", "<\\/")

    page = (HTML_TEMPLATE
            .replace("__LOGO__", logo_uri)
            .replace("__TITLE__", html.escape(args.title))
            .replace("__SUBTITLE__", html.escape(args.subtitle or payload["meta"]["langpair"]))
            .replace("__GENERATED__", payload["meta"]["generated"])
            .replace("__DATA__", data_json))

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(page, encoding="utf-8")
    return out_path, payload


def main():
    parser = argparse.ArgumentParser(description="生成术语提取重跑对比看板")
    parser.add_argument("--old-results", required=True)
    parser.add_argument("--new-results", required=True)
    parser.add_argument("--old-template", default="")
    parser.add_argument("--new-template", default="")
    parser.add_argument("--source", default="")
    parser.add_argument("--glossary", default="")
    parser.add_argument("--out", required=True)
    parser.add_argument("--logo", default=str(DEFAULT_LOGO))
    parser.add_argument("--title", default="术语提取 · 重跑对比看板")
    parser.add_argument("--subtitle", default="")
    parser.add_argument("--project", default="")
    parser.add_argument("--profile", default="")
    parser.add_argument("--langpair", default="")
    parser.add_argument("--extract-mode", default="")
    parser.add_argument("--model", default="")
    parser.add_argument("--old-run-label", default="")
    parser.add_argument("--new-run-label", default="")

    parser.add_argument("--token-stats", default="", help="包含旧/新 token 统计的 JSON 文件")
    parser.add_argument("--embed-files", action="store_true",
                        help="将明确指定的输入、结果和模板文件完整嵌入 HTML，谨慎分享")
    args = parser.parse_args()

    if not args.embed_files and (args.old_template or args.new_template):
        parser.error("模板附件需要显式指定 --embed-files")
    print("注意：看板包含原文片段和术语明细，请仅在授权范围内分享。")
    if args.embed_files:
        print("已启用完整文件附件。")

    out_path, payload = render(args)
    kpi = payload["kpi"]
    print(f"看板已生成：{out_path}")
    print(f"术语总数（按术语名去重）：旧 {kpi['old_unique_terms']} → 新 {kpi['new_unique_terms']}"
          f"　重合 {kpi['common_unique_terms']}　丢失 {kpi['removed_unique_terms']}"
          f"　新版新增 {kpi['added_unique_terms']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
