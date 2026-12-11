"""Review app. Run:  python app.py   then open http://127.0.0.1:5050

A reviewer sees each proposed change with its evidence and approves or rejects
it. Only an approval writes to the CRM (via bellhaven.executor).
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict

from flask import Flask, abort, redirect, render_template_string, request, url_for

from bellhaven import config, executor, pipeline, store

app = Flask(__name__)

KIND_LABEL = {
    "update_fields": "Update fields", "reparent": "Re-parent", "chow_split": "CHOW",
    "mark_duplicate": "Mark duplicate", "create_account": "Create account",
    "flag_needs_review": "Needs Review", "review_only": "Review only (no write)",
}
CATEGORY_LABEL = {
    "wrong_parent": "Wrong parent / acquisition", "duplicate": "Duplicates",
    "outdated_fields": "Outdated name or address", "new_location": "New location (no CRM account)",
    "not_on_website": "Under Bellhaven but not on website", "ambiguous": "Ambiguous — needs a human",
}
CATEGORY_ORDER = list(CATEGORY_LABEL)


def crm_link(account_id: str | None) -> str | None:
    if not account_id or account_id.startswith("<"):
        return None
    return f"{config.BASE_URL}/crm/{config.TOKEN}/accounts/{account_id}"


BASE = """
<!doctype html><html><head><meta charset="utf-8"><title>Bellhaven CRM Review</title>
<style>
 :root{--ink:#1c1c1a;--muted:#6f6a63;--line:#ece4d8;--bg:#fbf7f1;--cream:#f3e9dc;--yellow:#f5e14b;--rose:#c4314f;--green:#2b7a3d;--gold:#f5e14b}
 *{box-sizing:border-box}
 body{font-family:-apple-system,"SF Pro Text","Segoe UI",Helvetica,Arial,sans-serif;margin:0;background:var(--bg);color:var(--ink);font-size:14px;line-height:1.45}
 a{color:inherit;text-decoration:none} a.lnk{color:var(--ink);font-weight:600;box-shadow:inset 0 -6px 0 rgba(245,225,75,.6)} a.lnk:hover{box-shadow:inset 0 -18px 0 rgba(245,225,75,.6)}
 header{background:var(--ink);color:#fff;padding:16px 32px;display:flex;justify-content:space-between;align-items:center}
 header .muted{color:rgba(255,255,255,.6)} header .brand{font-family:Georgia,'Iowan Old Style','Times New Roman',serif;font-size:20px;color:var(--yellow);font-weight:700;letter-spacing:-.01em} header .brand span{color:#fff;font-weight:400;font-size:15px;margin-left:8px;font-family:-apple-system,Helvetica,Arial,sans-serif}
 .wrap{max-width:1120px;margin:0 auto;padding:24px 32px 120px}
 .bar{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px}
 .tabs a{display:inline-block;padding:6px 14px;margin-right:4px;border-radius:999px;color:var(--muted);font-size:13px}
 .tabs a:hover{background:var(--cream)} .tabs a.on{background:var(--ink);color:var(--yellow)}
 .tabs .n{opacity:.6;margin-left:4px}
 h2{font-size:12px;letter-spacing:.14em;text-transform:uppercase;color:var(--rose);font-weight:700;margin:30px 0 10px}
 h2 .cnt{background:var(--cream);color:var(--ink);border-radius:999px;padding:1px 8px;margin-left:6px;font-size:12px;letter-spacing:0}
 .list{background:#fff;border:1px solid var(--line);border-radius:14px;overflow:hidden;box-shadow:0 1px 2px rgba(60,40,10,.04)}
 .row{display:grid;grid-template-columns:28px 1fr 150px 90px 170px;align-items:center;gap:12px;padding:11px 16px;border-top:1px solid var(--line);cursor:pointer}
 .row:first-child{border-top:0} .row:hover{background:#fffbe6}
 .row.nochk{grid-template-columns:1fr 150px 90px 170px}
 .row .t1{font-weight:600} .row .t2{color:var(--muted);font-size:12.5px;margin-top:1px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
 .id{font-family:ui-monospace,Menlo,monospace;font-size:11.5px;color:#9a9f9b}
 .k{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--ink)}
 .k:before{content:"";width:8px;height:8px;border-radius:50%;background:#bbb}
 .k.chow_split:before{background:#d9902b}.k.reparent:before{background:#4a7fb5}.k.mark_duplicate:before{background:#8a63b0}
 .k.create_account:before{background:#3b8a55}.k.flag_needs_review:before{background:#c0504d}.k.update_fields:before{background:#9a9384}
 .k.review_only:before{background:#fff;border:1.5px dashed #888}
 .conf-dot{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--muted)}
 .conf-dot i{width:22px;height:5px;border-radius:3px;background:#e5e3dc;display:inline-block;position:relative;overflow:hidden}
 .conf-dot i:after{content:"";position:absolute;inset:0}
 .c-high i:after{background:#3b8a55}.c-medium i:after{background:#d9a52b;right:33%}.c-low i:after{background:#c0504d;right:66%}
 .c-low{color:#b03030;font-weight:600}.c-medium{color:#a5760a}.c-high{color:#2b7a3d}
 .pill{font-size:11px;padding:1px 7px;border-radius:999px;background:#e3ebf7;color:#2f5a8f;margin-left:6px;font-weight:500}
 table{border-collapse:collapse;width:100%} th,td{padding:7px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
 th{color:var(--muted);font-weight:500;width:34%} tr:last-child td,tr:last-child th{border-bottom:0}
 .card{background:#fff;border:1px solid var(--line);border-radius:14px;padding:16px 20px;margin:14px 0}
 .card>b:first-child{display:block;margin-bottom:8px}
 .diff-old{background:#fdeeee;color:#9b3a3a;text-decoration:line-through}.diff-new{background:#eaf6ec;font-weight:600}
 .sop{border-left:4px solid var(--yellow);background:#fffbe3}
 .conf{border-left:4px solid #c0504d;background:#fff7f7}.reo{border-left:4px solid #4a7fb5;background:#f4f8fd}
 .btn{padding:10px 20px;border:0;border-radius:10px;font-size:14px;font-weight:700;cursor:pointer}
 .approve{background:var(--yellow);color:var(--ink)}.approve:hover{filter:brightness(.96)}.reject{background:#fff;color:var(--rose);border:1.5px solid var(--rose)}.gold{background:var(--cream);color:var(--ink)}
 .muted{color:var(--muted);font-size:13px}
 textarea{width:100%;height:56px;font-family:inherit;border:1px solid var(--line);border-radius:8px;padding:8px}
 .flash{padding:10px 14px;border-radius:8px;margin:12px 0}.ok{background:#eaf6ec}.err{background:#fdeeee}
 code{background:#f0efe9;padding:1px 5px;border-radius:4px;font-size:12.5px}
 .actionbar{position:fixed;left:0;right:0;bottom:0;background:#fff;border-top:1px solid var(--line);padding:12px 32px;display:flex;gap:10px;justify-content:center;box-shadow:0 -4px 16px rgba(0,0,0,.04)}
 .grp{font-size:11px;letter-spacing:0;text-transform:none;color:var(--muted);font-weight:500;margin-left:10px;border-bottom:1px dotted #aaa}
 .selall{display:flex;align-items:center;gap:6px;font-weight:600;margin-right:6px}
 .actionbar{align-items:center}
 h1{font-family:Georgia,'Iowan Old Style','Times New Roman',serif;font-size:28px;margin:6px 0 8px;font-weight:700;letter-spacing:-.01em}
 .meta{display:flex;gap:16px;align-items:center;flex-wrap:wrap;color:var(--muted);font-size:13px;margin-bottom:6px}
</style></head><body>
<header><a href="/" class="brand">Bellhaven ↔ CRM<span>review queue</span></a>
<span class="muted" style="color:#dfe">{{ last_run_text }}</span></header>
<div class="wrap">{% block body %}{% endblock %}</div></body></html>
"""

INDEX = BASE.replace("{% block body %}{% endblock %}", """
<div class="bar"><div class="tabs">
{% for s in ['pending','applied','reviewed','rejected','failed','obsolete'] %}
 <a href="/?status={{s}}" class="{{ 'on' if s==status }}">{{ s|capitalize }}<span class="n">{{ counts.get(s,0) }}</span></a>
{% endfor %}</div>
<form method="post" action="/run"><button class="btn gold">Run pipeline now</button></form></div>
{% if msg %}<div class="flash {{ 'err' if 'ERR' in msg else 'ok' }}">{{ msg }}</div>{% endif %}
{% if not groups %}<p class="muted">Nothing here.</p>{% endif %}
<form method="post" action="/bulk">
{% for cat, rows in groups %}
 <h2>{{ cat_label.get(cat, cat) }}<span class="cnt">{{ rows|length }}</span>
 {% if status=='pending' %}<a class="grp" href="#" onclick="return toggleGroup(this)">select group</a>{% endif %}</h2>
 <div class="list">
 {% for r in rows %}
  <div class="row {{ '' if status=='pending' else 'nochk' }}" onclick="if(event.target.tagName!=='INPUT')location='/p/{{ r.key }}'">
   {% if status=='pending' %}<input type="checkbox" name="key" value="{{ r.key }}">{% endif %}
   <div><div class="t1">{{ r.primary }}{% if r.reopened %}<span class="pill">re-opened</span>{% endif %}</div>
        <div class="t2">{{ r.secondary }}</div></div>
   <div><span class="k {{ r.kind }}">{{ kind_label[r.kind] }}</span></div>
   <div class="conf-dot c-{{ r.confidence }}"><i></i>{{ r.confidence }}</div>
   <div class="id">{% if status!='pending' %}{{ r.decided_at }}{% else %}{{ r.target }}{% endif %}</div>
  </div>
 {% endfor %}</div>
{% endfor %}
{% if status=='pending' and groups %}<div class="actionbar">
<label class="selall"><input type="checkbox" id="selall" onchange="document.querySelectorAll('input[name=key]').forEach(c=>c.checked=this.checked);upd()"> Select all</label>
<span class="muted" id="selcount">0 selected</span>
<button class="btn approve" name="action" value="approve" onclick="return confirmBulk('approve')">Approve selected</button>
<button class="btn reject" name="action" value="reject" onclick="return confirmBulk('reject')">Reject selected</button></div>{% endif %}
</form>
<script>
function upd(){const all=[...document.querySelectorAll('input[name=key]')],n=all.filter(c=>c.checked).length;
 const el=document.getElementById('selcount'); if(el) el.textContent=n+' selected';
 const sa=document.getElementById('selall'); if(sa){sa.checked=n&&n===all.length; sa.indeterminate=n>0&&n<all.length;}}
function toggleGroup(a){const boxes=[...a.closest('h2').nextElementSibling.querySelectorAll('input[name=key]')];
 const on=!boxes.every(c=>c.checked); boxes.forEach(c=>c.checked=on); upd(); return false;}
function confirmBulk(act){const n=document.querySelectorAll('input[name=key]:checked').length;
 if(!n){return false} return confirm((act==='approve'?'Approve and write ':'Reject ')+n+' proposal(s)?');}
document.addEventListener('change',e=>{if(e.target.name==='key')upd()});
</script>
""")

DETAIL = BASE.replace("{% block body %}{% endblock %}", """
<p class="muted"><a href="/?status={{ row.status }}">← Back to queue</a></p>
<h1>{{ p.title }}</h1>
<div class="meta"><span class="k {{ p.kind }}">{{ kind_label[p.kind] }}</span><span>{{ cat_label.get(p.category, p.category) }}</span>
 <span class="conf-dot c-{{ p.confidence }}"><i></i>{{ p.confidence }} confidence</span><span>status: <b>{{ row.status }}</b></span>
 {% if link %}<a class="lnk" href="{{ link }}" target="_blank">Open in CRM ↗</a>{% endif %}</div>
{% if msg %}<div class="flash {{ 'err' if 'ERR' in msg else 'ok' }}">{{ msg }}</div>{% endif %}

<div style="display:flex;gap:16px">
 <div class="card" style="flex:1"><b>Website (source of truth for operations)</b>
 {% if p.website %}<table>
  {% for k in ['name','street','city','state','zip','care','administrator','phone','found_on'] %}<tr><th>{{k}}</th><td>{{ p.website[k] }}</td></tr>{% endfor %}
  <tr><th>page</th><td><a class="lnk" href="{{ p.website.url }}" target="_blank">{{ p.website.url.split('/')[-1] }} ↗</a></td></tr></table>
 {% else %}<p class="muted">Not on the website.</p>{% endif %}</div>
 <div class="card" style="flex:1"><b>CRM account (current)</b>
 {% if p.account %}<table>
  {% for k in ['account_id','name','parent_name','billing_street','billing_city','billing_state','billing_zip','care_type','status','lifetime_revenue','outstanding_ar'] %}
   <tr><th>{{k}}</th><td>{{ p.account.get(k) }}</td></tr>{% endfor %}</table>
 {% else %}<p class="muted">No CRM account yet.</p>{% endif %}</div>
</div>

{% if p.reopened_because %}<div class="card reo"><b>Re-opened</b> — previously <b>{{ p.reopened_because.previous_decision }}</b> at {{ p.reopened_because.decided_at }}; proposed again because the source data changed:
<ul>{% for w in p.reopened_because.what_changed %}<li>{{ w }}</li>{% endfor %}</ul></div>{% endif %}

{% if p.conflicts %}<div class="card conf"><b>Conflicts — what does NOT agree</b><ul>{% for c in p.conflicts %}<li>{{ c }}</li>{% endfor %}</ul></div>{% endif %}

{% if p.candidates %}<div class="card"><b>Candidate CRM accounts</b> (not linked — a human decides)
<table><tr>{% for k in p.candidates[0].keys() %}<th>{{k}}</th>{% endfor %}</tr>
{% for c in p.candidates %}<tr>{% for k,v in c.items() %}<td>{% if k=='account_id' %}<a class="lnk" href="{{ crm_base }}/{{ v }}" target="_blank">{{ v }}</a>{% else %}{{ v }}{% endif %}</td>{% endfor %}</tr>{% endfor %}</table></div>{% endif %}

{% if p.sop %}<div class="card sop"><b>Billing SOP check</b> — lifetime_revenue = <b>${{ '{:,.0f}'.format(p.sop.lifetime_revenue) }}</b>,
 outstanding_ar = <b>${{ '{:,.0f}'.format(p.sop.outstanding_ar) }}</b>, current parent: {{ p.sop.current_parent }}<br>→ {{ p.sop.decision }}</div>{% endif %}

{% if p.kind == 'review_only' %}<div class="card"><b>Proposed change:</b> none. This item only asks a human to look; approving it records that it was reviewed and writes nothing to the CRM.</div>{% else %}<div class="card"><b>Proposed change</b>
{% if p.create %}<p>{{ 'Step 1 — create NEW account:' if p.kind=='chow_split' else 'Create account:' }}</p>
 <table>{% for k,v in p.create.items() %}<tr><th>{{k}}</th><td class="diff-new">{{ v }}{% if k=='parent_id' %} (Bellhaven Senior Living){% endif %}</td></tr>{% endfor %}</table>{% endif %}
{% if p.changes %}{% if p.kind=='chow_split' %}<p>Step 2 — on the OLD account <code>{{ p.target }}</code>, set only the CHOW pointer (everything else stays exactly as is):</p>{% endif %}
 <table><tr><th>field</th><th>before</th><th>after</th></tr>
 {% for f,(b,a) in p.changes.items() %}<tr><td>{{f}}</td><td class="diff-old">{{ b or '—' }}</td><td class="diff-new">{{ a }}</td></tr>{% endfor %}</table>{% endif %}
 <p class="muted">Note appended on apply: “[date {{ tag }}] {{ p.note }}”</p>
</div>{% endif %}

<div class="card"><b>Evidence</b><ul>{% for e in p.evidence %}<li>{{ e }}</li>{% endfor %}</ul></div>

{% if history %}<div class="card"><b>Previous decisions</b> (re-opened because the source data changed)
<ul>{% for h in history %}<li>{{ h.status }} at {{ h.decided_at }} — {{ h.note or '' }}</li>{% endfor %}</ul></div>{% endif %}

{% if row.status in ('pending','failed') %}
<form method="post" class="card"><label class="muted">Reviewer note (optional)</label><textarea name="note"></textarea><br><br>
 {% if p.kind == 'review_only' %}<button class="btn approve" formaction="/p/{{ row.key }}/approve">Mark as reviewed (no CRM write)</button>
 <button class="btn reject" formaction="/p/{{ row.key }}/reject">Dismiss</button>
 {% else %}<button class="btn approve" formaction="/p/{{ row.key }}/approve">Approve &amp; write to CRM</button>
 <button class="btn reject" formaction="/p/{{ row.key }}/reject">Reject</button>{% endif %}
 {% if row.status=='failed' and result %}<p class="muted">Last attempt:</p><pre style="white-space:pre-wrap;font-size:12px">{{ result }}</pre>{% endif %}</form>
{% else %}<div class="card"><b>Decision:</b> {{ row.status }} at {{ row.decided_at }} {{ row.reviewer_note or '' }}
 {% if result %}<pre style="white-space:pre-wrap;font-size:12px">{{ result }}</pre>{% endif %}
 {% if created_link %}<p><a class="lnk" href="{{ created_link }}" target="_blank">open newly created account in CRM ↗</a></p>{% endif %}</div>{% endif %}
""")


def last_run_text(con) -> str:
    r = con.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    if not r:
        return "no runs yet"
    return (f"last run #{r['id']} {r['finished_at'] or r['started_at']} · {r['status']} · "
            f"{r['n_locations']} locations · new {r['n_new']}, skipped (already decided) {r['n_skipped']}, "
            f"reopened {r['n_reopened']}")


@app.get("/")
def index():
    con = store.connect()
    status = request.args.get("status", "pending")
    rows = con.execute("SELECT * FROM proposals WHERE status=? ORDER BY category, title", (status,)).fetchall()
    counts = Counter(r["status"] for r in con.execute("SELECT status FROM proposals"))
    g = defaultdict(list)
    for r in rows:
        p = json.loads(r["payload"])
        name = ((p.get("account") or {}).get("name") or (p.get("website") or {}).get("name") or r["target"])
        if p["kind"] == "create_account":
            name = p["create"]["name"]
        sec = r["title"].split(": ", 1)[0] if ": " in r["title"] else r["title"]
        detail = ""
        if p.get("changes") and p["kind"] in ("update_fields", "reparent", "mark_duplicate", "flag_needs_review"):
            detail = " · " + ", ".join(f"{f}: {str(b or '—')[:28]} → {str(a)[:34]}" for f, (b, a) in p["changes"].items()
                                        if f != "parent_id") if p["kind"] != "reparent" else " · from " + (p.get("sop") or {}).get("current_parent", "").replace(" (Parent Account)", "")
        if p["kind"] == "update_fields":
            sec = "Update"
            detail = " · " + "; ".join(f"{f}: {b or '—'} → {a}" for f, (b, a) in p["changes"].items())
        if p["kind"] == "mark_duplicate":
            detail = " → keep " + r["title"].split(" → ", 1)[-1]
        if p["kind"] == "chow_split":
            detail = f" · revenue ${p['sop']['lifetime_revenue']:,.0f}, AR ${p['sop']['outstanding_ar']:,.0f}"
        if p["kind"] == "review_only":
            name, detail = r["title"].replace("Check by hand: ", ""), ""
            sec = "Look at candidates, no CRM write"
        g[r["category"]].append({**dict(r), "primary": name, "secondary": sec + detail,
                                 "reopened": "reopened_because" in p})
    groups = sorted(g.items(), key=lambda kv: CATEGORY_ORDER.index(kv[0]) if kv[0] in CATEGORY_ORDER else 99)
    return render_template_string(INDEX, groups=groups, counts=counts, status=status, msg=request.args.get("msg"),
                                  kind_label=KIND_LABEL, cat_label=CATEGORY_LABEL, last_run_text=last_run_text(con))


@app.get("/p/<path:key>")
def detail(key):
    con = store.connect()
    row = store.get(con, key) or abort(404)
    p = json.loads(row["payload"])
    result = json.loads(row["result"]) if row["result"] else None
    created = result.get("created") if isinstance(result, dict) else None
    return render_template_string(
        DETAIL, row=row, p=p, kind_label=KIND_LABEL, cat_label=CATEGORY_LABEL, tag=config.NOTE_TAG,
        history=json.loads(row["history"] or "[]"), msg=request.args.get("msg"),
        result=json.dumps(result, indent=2) if result else None,
        link=crm_link(p["target"] if p["kind"] != "create_account" else None),
        created_link=crm_link(created), crm_base=f"{config.BASE_URL}/crm/{config.TOKEN}/accounts",
        last_run_text=last_run_text(con))


def _approve(con, key, note) -> str:
    row = store.get(con, key)
    if not row or row["status"] not in ("pending", "failed"):
        return f"ERR {key}: not pending"
    p = json.loads(row["payload"])
    try:
        result = executor.apply(p)
        status = "reviewed" if p["kind"] == "review_only" else "applied"
        store.decide(con, key, status, note, result)
        return f"{status.capitalize()}: {row['title']}"
    except executor.PartialFailure as e:
        store.decide(con, key, "failed", note, {"error": str(e), "steps": e.steps})
        return f"ERR {row['title']}: {e}"
    except Exception as e:  # show the reviewer exactly what went wrong
        store.decide(con, key, "failed", note, {"error": str(e)})
        return f"ERR {row['title']}: {e}"


@app.post("/p/<path:key>/approve")
def approve(key):
    con = store.connect()
    msg = _approve(con, key, request.form.get("note", ""))
    return redirect(url_for("detail", key=key, msg=msg))


@app.post("/p/<path:key>/reject")
def reject(key):
    con = store.connect()
    store.decide(con, key, "rejected", request.form.get("note", ""))
    return redirect(url_for("detail", key=key, msg="Rejected — nothing was written to the CRM."))


@app.post("/bulk")
def bulk():
    con = store.connect()
    keys, action = request.form.getlist("key"), request.form.get("action")
    msgs = []
    for k in keys:
        if action == "approve":
            msgs.append(_approve(con, k, "bulk approve"))
        else:
            store.decide(con, k, "rejected", "bulk reject")
            msgs.append(f"Rejected {k}")
    return redirect(url_for("index", msg=" · ".join(msgs) or "nothing selected"))


@app.post("/run")
def run_now():
    try:
        s = pipeline.run()
        msg = (f"Run #{s['run_id']} {s['status']}: {s.get('proposals_generated', 0)} generated · new {s.get('n_new', 0)} · "
               f"skipped (already decided) {s.get('n_skipped', 0)} · reopened {s.get('n_reopened', 0)} · obsolete {s.get('n_obsolete', 0)}"
               if s["status"] == "ok" else f"ERR {s.get('message')}")
    except Exception as e:
        msg = f"ERR pipeline failed: {e}"
    return redirect(url_for("index", msg=msg))


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5050, debug=False)
