"""Build the offline field catalogue from reviewed, human-written findings."""
import argparse
from html import escape
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent

STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f7f6f0;color:#142d32;font:16px/1.53 system-ui,sans-serif}
main{width:min(1180px,92%);margin:0 auto 5rem}header{padding:42px 0 25px;border-top:6px solid #142d32}
h1,h2,h3,p{margin:0}h1{font:500 clamp(38px,6vw,78px)/1.07 Georgia,serif;letter-spacing:-.04em;margin:19px 0}
h2{font-size:22px;line-height:1.23;letter-spacing:-.025em}h3{font-size:16px}
.intro{max-width:760px;font-size:18px}small,.tag,summary,label,.count,button{font:600 12px/1.4 ui-monospace,monospace;letter-spacing:.06em;text-transform:uppercase}
.top,.filters,nav,.foot{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:12px}
a{color:#185367;text-underline-offset:.2em}a:focus-visible,button:focus-visible,summary:focus-visible,input:focus-visible{outline:3px solid #286bcf;outline-offset:3px}
nav{justify-content:flex-start;gap:6px}button,input{padding:11px 14px;border:1px solid #aeb8b6;border-radius:4px;background:transparent;color:inherit}
input{max-width:100%;font-size:16px}button,summary{cursor:pointer}button[aria-pressed=true]{background:#142d32;border-color:#142d32;color:white}
.filters{padding:18px 0;border-block:1px solid #b9c3c0}label{display:flex;align-items:center;gap:8px;max-width:100%}
.count{display:block;margin:20px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(345px,100%),1fr));gap:16px;align-items:start}
article{--ink:#35566a;background:white;padding:22px;border:1px solid #dedfd9;border-top:4px solid var(--ink);border-radius:4px;overflow-wrap:anywhere}
article[data-field=energy]{--ink:#94600d}article[data-field=mechanical]{--ink:#973c28}article[data-field=aerospace]{--ink:#006961}
.tag{color:var(--ink);display:block;margin-bottom:12px}.num{font:500 36px/1.1 Georgia,serif;color:var(--ink);margin:22px 0 4px;letter-spacing:-.025em}
.unit{display:block;color:#546465;font-size:14px;margin-bottom:14px}article p{font-size:15px}details{margin-top:16px;border-top:1px solid #e3e5e3;padding:14px 0 0}
details p{margin:10px 0}summary{color:var(--ink)}.foot{justify-content:flex-start;font-size:14px;margin-top:18px}footer{margin-top:36px;border-top:1px solid #bcc6c2;padding-top:20px;font-size:14px}
.chart{margin:22px 0 10px;padding:20px 22px;background:#e6eeea;border-radius:5px}.chart p{font-size:14px;margin-top:6px}
.row{display:grid;grid-template-columns:minmax(100px,200px) 1fr 64px;gap:10px;align-items:center;font-size:14px;margin:9px 0}
.track{background:#ceded9;height:12px}.bar{height:100%;background:#167368}.row b{text-align:right;font-variant-numeric:tabular-nums}
[hidden]{display:none!important}@media(max-width:540px){article{padding:18px}.row{grid-template-columns:105px 1fr 46px}input{min-width:0;width:100%}header{padding-top:24px}}
@media print{.filters,.count{display:none}article{break-inside:avoid}.grid{display:block}}
"""

SCRIPT = """
const search=document.querySelector('input'), buttons=[...document.querySelectorAll('button[data-show]')];
const cards=[...document.querySelectorAll('article')];
let chosen='all';
function filter(){
  const words=search.value.toLowerCase().trim().split(/\\s+/);
  for(const card of cards){
    card.hidden=(chosen!=='all' && card.dataset.field!==chosen)
      || !words.every(term=>card.textContent.toLowerCase().includes(term));
  }
  for(const button of buttons)button.setAttribute('aria-pressed',String(button.dataset.show===chosen));
  const shown=cards.filter(c=>!c.hidden).length;
  document.querySelector('.count').textContent=shown ? shown+' of '+cards.length+' records' : 'No matches. Clear the search or change fields.';
}
for(const button of buttons)button.addEventListener('click',()=>{chosen=button.dataset.show;filter()});
search.addEventListener('input',filter);
const more=document.querySelector('#expand');
more.addEventListener('click',()=>{
  const open=more.getAttribute('aria-pressed')!=='true';
  document.querySelectorAll('details').forEach(d=>d.open=open);
  more.setAttribute('aria-pressed',String(open));
  more.textContent=open?'Collapse all':'Show limits';
});
filter();
"""


def render(data):
    title = escape(data["title"])
    items = data["records"]
    parts = ['<!doctype html><html lang="en"><meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width,initial-scale=1">',
             f'<title>{title} · Field studies</title><style>{STYLE}</style><main><header>',
             '<div class="top"><small>Research / Field studies</small><small>01 &nbsp;·&nbsp; 14 Dec 2026</small></div>',
             f'<h1>{title}</h1><p class="intro">{escape(data["intro"])}</p>']
    if data.get("chart"):
        chart = data["chart"]
        parts.append(f'<section class="chart"><h3>{escape(chart["title"])}</h3>')
        for name, value in chart["values"]:
            width = 100 * value / chart["scale"]
            if not 0 <= width <= 100:
                raise ValueError("invalid chart scale")
            parts.append(f'<div class="row"><span>{escape(name)}</span><div class="track">'
                         f'<div class="bar" style="width:{width:.3f}%"></div></div><b>{value}</b></div>')
        parts.append(f'<p>{escape(chart["note"])}</p></section>')
    parts.append('</header><div class="filters"><nav aria-label="Filter records">')
    fields = list(dict.fromkeys(r["field"] for r in items))
    if len(fields) > 1:
        for name in ["all"] + fields:
            parts.append(f'<button data-show="{escape(name)}" aria-pressed="false">{escape(name)}</button>')
    parts.append('<button id="expand" aria-pressed="false">Show limits</button></nav>'
                 '<label>Find <input type="search" placeholder="Topic or study ID"></label></div>'
                 '<span class="count" aria-live="polite"></span><section class="grid">')
    for record in items:
        r = {k: escape(v) for k, v in record.items() if isinstance(v, str)}
        parts.append(f"""<article data-field="{r['field']}">
<span class="tag">{r['field']} &nbsp;/&nbsp; {r['id']}</span><h2>{r['title']}</h2>
<div class="num">{r['value']}</div><span class="unit">{r['unit']}</span>
<p>{r['finding']}</p><details><summary>Limits and next test</summary>
<p>{r['limit']}</p><p><strong>Next test</strong> &nbsp;{r['next']}</p></details><div class="foot">""")
        for text, url in record["links"].items():
            if not url.startswith(("https://github.com/", "./", "../")):
                raise ValueError("invalid report link")
            parts.append(f'<a href="{escape(url)}">{escape(text)}</a>')
        parts.append('</div></article>')
    parts.extend(['</section><footer>Model comparisons and evidence reviews • No physical qualification. '
                  'Study links open the reviewed revisions. Private links require GitHub access.</footer></main>',
                  f'<script>{SCRIPT}</script></html>\n'])
    return "\n".join(parts)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    output = HERE / "docs" / "index.html"
    body = render(json.loads((HERE / "docs" / "results.json").read_bytes()))
    if args.verify:
        if output.read_bytes() != body.encode():
            raise SystemExit("Results explorer differs from its source")
    else:
        output.write_bytes(body.encode())
