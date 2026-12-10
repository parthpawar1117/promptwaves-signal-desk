"""PromptWaves Research Desk — Streamlit terminal."""
from __future__ import annotations

import html

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from desk.agents.llm import provider
from desk.data import market as M
from desk.models import DISCLAIMER
from desk.pipeline import run_analysis
from desk.risk.engine import RiskLimits
from desk.shocks import SCENARIOS
from desk.ui.explain import explain

st.set_page_config(page_title="Signal Desk · PromptWaves", page_icon="◆", layout="wide")

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;600&display=swap');
:root { --bg:#0a0d12; --panel:#10151d; --line:#1e2733; --muted:#8392a5; --text:#e6edf3; --acc:#d4a95a;
        --ok:#3fb68b; --bad:#e5534b; --warn:#d29922; --blue:#58a6ff; }
html, body, [class*="css"], .stApp { font-family: 'Inter', sans-serif; background: var(--bg); color: var(--text); }
.stApp { background: radial-gradient(1200px 500px at 10% -10%, #15202d 0%, var(--bg) 55%); }
section[data-testid="stSidebar"] { background: #0c1017; border-right: 1px solid var(--line); }
h1, h2, h3 { letter-spacing: -0.02em; }
.mono { font-family: 'JetBrains Mono', monospace; }
.hero { padding: 26px 30px; border: 1px solid var(--line); border-radius: 14px;
        background: linear-gradient(135deg, #111924 0%, #0d1219 100%); margin-bottom: 18px; }
.hero h1 { font-size: 40px; margin: 0; font-weight: 700; }
.hero h1 span { color: var(--acc); }
.hero p { color: var(--muted); margin: 6px 0 0 0; }
.kpi { border: 1px solid var(--line); background: var(--panel); border-radius: 12px; padding: 14px 16px; height: 100%; }
.kpi .l { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: .12em; }
.kpi .v { font-size: 22px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-weight: 700; margin-top: 4px; font-family: 'JetBrains Mono', monospace; }
.kpi .s { color: var(--muted); font-size: 12px; margin-top: 2px; }
.card { border: 1px solid var(--line); background: var(--panel); border-radius: 12px; padding: 16px 18px; margin-bottom: 12px; }
.card h4 { margin: 0 0 8px 0; font-size: 15px; }
.badge { display:inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600;
         letter-spacing: .04em; font-family: 'JetBrains Mono', monospace; }
.b-ok { background: rgba(63,182,139,.14); color: var(--ok); border: 1px solid rgba(63,182,139,.4); }
.b-bad { background: rgba(229,83,75,.14); color: var(--bad); border: 1px solid rgba(229,83,75,.45); }
.b-warn { background: rgba(210,153,34,.14); color: var(--warn); border: 1px solid rgba(210,153,34,.45); }
.b-info { background: rgba(88,166,255,.12); color: var(--blue); border: 1px solid rgba(88,166,255,.4); }
.claim { border-left: 3px solid var(--line); padding: 8px 12px; margin: 8px 0; background: #0d1218; border-radius: 0 8px 8px 0; }
.claim.ok { border-left-color: var(--ok); } .claim.bad { border-left-color: var(--bad); }
.claim .q { color: var(--muted); font-size: 12px; font-family: 'JetBrains Mono', monospace; margin-top: 4px; }
.claim .r { font-size: 12px; margin-top: 4px; }
.strike { text-decoration: line-through; color: #a35; }
.disc { border: 1px solid rgba(210,153,34,.45); background: rgba(210,153,34,.08); color: #e3c37a; border-radius: 10px;
        padding: 10px 14px; font-size: 13px; margin: 8px 0 16px 0; }
.sec { border: 1px solid rgba(229,83,75,.5); background: rgba(229,83,75,.07); border-radius: 12px; padding: 14px 16px; margin-bottom: 12px; }
mark.inj { background: rgba(229,83,75,.35); color: #ffd7d5; padding: 0 2px; border-radius: 3px; }
.small { font-size: 12px; color: var(--muted); }
div[data-testid="stMetric"] { background: var(--panel); border: 1px solid var(--line); border-radius: 12px; padding: 10px 14px; }
.stButton>button { border-radius: 8px; border: 1px solid var(--line); background: #141b25; color: var(--text); }
.stButton>button:hover { border-color: var(--acc); color: var(--acc); }
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)

PAGES = ["Research Overview", "AI Research Desk", "Agent Debate", "Evidence & Citations", "Security Centre",
         "Portfolio & Risk", "Market Shock Lab", "Settings"]


# ---------------- cached data ----------------
@st.cache_data(ttl=900, show_spinner=False)
def cached_prices(tickers: tuple[str, ...]) -> pd.DataFrame:
    return M.fetch_prices(list(tickers))


@st.cache_data(ttl=3600, show_spinner=False)
def cached_resolve(t: str):
    tk, name, sector = M.resolve(t)
    info = M.fetch_info(tk)
    info = dict(info or {})
    info["longName"], info["_sector"] = name, sector
    return tk, info


@st.cache_data(ttl=900, show_spinner=False)
def cached_news(t: str, name: str):
    return M.fetch_news(t, name, M.now_iso())


def ss(key, default):
    if key not in st.session_state:
        st.session_state[key] = default
    return st.session_state[key]


ss("feed", [])
ss("result", None)
ss("prev", None)
ss("lang", "en")
ss("red_team", False)
ss("limits", RiskLimits())
ss("error", None)


def run(ticker: str):
    st.session_state.error = None
    try:
        tk, info = cached_resolve(ticker)
        prices = cached_prices(tuple(sorted(set(list(M.UNIVERSE) + [tk, M.INDEX]))))
        news = cached_news(tk, info["longName"])
        msg = ("Agents researching, debating and verifying with Gemini… (about 30–60 seconds)"
               if provider()["name"] != "none" else
               "Agents researching, debating and verifying (rule-based, a few seconds)…")
        with st.spinner(msg):
            r = run_analysis(tk, list(st.session_state.feed), prices=prices, info=info, news=list(news),
                             red_team=st.session_state.red_team, limits=st.session_state.limits)
        st.session_state.prev = st.session_state.result
        st.session_state.result = r
    except M.InvalidTicker as e:
        st.session_state.error = f"Invalid ticker: {e}"
    except M.DataUnavailable as e:
        st.session_state.error = f"Market data unavailable: {e}. Try again in a minute."
    except Exception as e:  # keep the desk alive in front of judges
        st.session_state.error = f"Analysis failed ({type(e).__name__}): {e}"


def badge(text, kind="info"):
    return f'<span class="badge b-{kind}">{html.escape(text)}</span>'


def kpi(label, value, sub=""):
    return f'<div class="kpi"><div class="l">{label}</div><div class="v">{value}</div><div class="s">{sub}</div></div>'


def disclaimer():
    st.markdown(f'<div class="disc">⚠ {DISCLAIMER}</div>', unsafe_allow_html=True)


def claim_html(c, docs_by_id):
    d = docs_by_id.get(c.doc_id)
    ok = c.status == "VERIFIED"
    src = f'{html.escape(d.source)} · tier {d.tier}' if d else "unknown source"
    link = f' · <a href="{html.escape(d.url)}" target="_blank">open</a>' if d and d.url else ""
    rt = " " + badge("RED-TEAM TEST", "warn") if c.red_team else ""
    text = html.escape(c.text) if ok else f'<span class="strike">{html.escape(c.text)}</span>'
    return (f'<div class="claim {"ok" if ok else "bad"}"><b class="mono">{c.id}</b> '
            f'{badge(c.status, "ok" if ok else "bad")}{rt} {text}'
            f'<div class="q">“{html.escape(c.quote[:220])}” — [{html.escape(c.doc_id or "none")}] {src}{link}</div>'
            f'<div class="r">{"✓" if ok else "✗"} {html.escape(c.reason)}</div></div>')


# ---------------- sidebar ----------------
with st.sidebar:
    st.markdown("### ◆ Signal Desk")
    st.caption("PromptWaves · jsmyn.labs")
    choices = list(M.UNIVERSE) + ["Custom…"]
    pick = st.selectbox("Stock (NSE)", choices, index=choices.index("HDFCBANK.NS"),
                        format_func=lambda t: f"{M.UNIVERSE[t][0]} · {t}" if t in M.UNIVERSE else t)
    ticker = st.text_input("NSE symbol", "TATAMOTORS.NS") if pick == "Custom…" else pick
    if st.button("▶ Run research", use_container_width=True, type="primary"):
        run(ticker)
    page = st.radio("Navigate", PAGES, label_visibility="collapsed")
    st.session_state.lang = "hi" if st.toggle("हिन्दी explanations", st.session_state.lang == "hi") else "en"
    p = provider()
    st.markdown(f"**Engine** {badge(p['name'] + ' · ' + p['model'], 'ok' if p['name'] != 'none' else 'warn')}",
                unsafe_allow_html=True)
    st.caption(f"LLM status: {r_status}" if (r_status := (st.session_state.result or {}).get("llm_status")) else "")
    st.markdown(f"**Live feed items** {badge(str(len(st.session_state.feed)), 'info')}", unsafe_allow_html=True)
    st.caption("Prices: Yahoo Finance end-of-day/delayed, not real-time.")

if st.session_state.result is None and st.session_state.error is None:
    run(ticker)

r = st.session_state.result
if st.session_state.error:
    st.error(st.session_state.error)
if r is None:
    st.stop()
docs_by_id = {d.id: d for d in r["docs"]}
ex = explain(r, st.session_state.lang)
fc = r["forecast"]


def delta_note():
    prev = st.session_state.prev
    if prev and prev["ticker"] == r["ticker"]:
        d = (fc["prob"] - prev["forecast"]["prob"]) * 100
        return f"{d:+.1f} pp vs previous run"
    return "first run"


# ---------------- pages ----------------
if page == "Research Overview":
    st.markdown('<div class="hero"><h1>Find the signal. <span>Ignore the noise.</span></h1>'
                '<p>An autonomous research desk for Indian stocks that verifies every claim, rejects manipulation '
                'and explains itself. Other AI agents generate answers — this desk checks whether they deserve '
                'to be trusted.</p></div>', unsafe_allow_html=True)
    disclaimer()
    c = st.columns(3) + st.columns(3)
    c[0].markdown(kpi("Stock", r["ticker"].replace(".NS", ""), r["name"]), unsafe_allow_html=True)
    c[1].markdown(kpi("Last close", f"₹{r['last_close']:,.0f}", f"{r['last_date']} · delayed"), unsafe_allow_html=True)
    c[2].markdown(kpi("P(beat Nifty, 4w)", f"{fc['prob']:.0%}", f"{r['direction']} · {delta_note()}"),
                  unsafe_allow_html=True)
    c[3].markdown(kpi("Claims verified", f"{len(r['verified'])}/{len(r['claims'])}", f"{len(r['blocked'])} blocked"),
                  unsafe_allow_html=True)
    c[4].markdown(kpi("Quarantined", str(len(r["quarantined"])), f"{len(r['flagged'])} security flag(s)"),
                  unsafe_allow_html=True)
    c[5].markdown(kpi("Portfolio risk", r["risk"]["label"], f"score {r['risk']['score']}/100"), unsafe_allow_html=True)
    st.write("")
    left, right = st.columns([3, 2])
    with left:
        prices = cached_prices(tuple(sorted(set(list(M.UNIVERSE) + [r["ticker"], M.INDEX]))))
        df = prices[[r["ticker"], M.INDEX]].dropna().tail(250)
        df = df / df.iloc[0] * 100
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=df.index, y=df[r["ticker"]], name=r["name"], line=dict(color="#d4a95a", width=2)))
        fig.add_trace(go.Scatter(x=df.index, y=df[M.INDEX], name="Nifty 50", line=dict(color="#58a6ff", width=1.5)))
        fig.update_layout(template="plotly_dark", height=340, margin=dict(l=10, r=10, t=30, b=10),
                          title="1-year relative performance (rebased to 100)", paper_bgcolor="rgba(0,0,0,0)",
                          plot_bgcolor="rgba(0,0,0,0)", legend=dict(orientation="h"))
        st.plotly_chart(fig, use_container_width=True)
    with right:
        st.markdown(f'<div class="card"><h4>In plain words</h4><p><b>{html.escape(ex["headline"])}</b></p>'
                    f'<p>{html.escape(ex["why"])}</p><p>{html.escape(ex["risks"])}</p>'
                    f'<p>{html.escape(ex["trust"])}</p></div>', unsafe_allow_html=True)
    st.markdown(f'<div class="small">Data retrieved {r["retrieved"]} · pipeline {r["elapsed"]}s · '
                f'engine {r["llm"]["name"]} · sources: Yahoo Finance (yfinance), Google News RSS, live feed</div>',
                unsafe_allow_html=True)
    with st.expander("Pipeline log"):
        for line in r["log"]:
            st.write("•", line)

elif page == "AI Research Desk":
    st.header("Research thesis")
    disclaimer()
    a, b, c, d = st.columns(4)
    a.metric("Direction", r["direction"], delta_note())
    b.metric("Probability of beating Nifty 50", f"{fc['prob']:.1%}")
    c.metric("Horizon", f"{r['horizon_days']} trading days (~4 weeks)")
    d.metric("Confidence", r["confidence"])
    st.markdown(f'<div class="card"><h4>Judge thesis</h4>{html.escape(r["judge"]["thesis"])}'
                f'<div class="small">Judge engine: {html.escape(r["judge"]["engine"])}</div></div>',
                unsafe_allow_html=True)
    st.subheader("How the probability was built")
    wf = go.Figure(go.Waterfall(
        measure=["absolute", "relative", "relative", "total"],
        x=["Historical base rate", "Verified evidence (Judge)", "Macro rules", "Final (capped ±15pp)"],
        y=[fc["base"] * 100, r["judge"]["evidence_pp"], r["macro_pp"], 0],
        text=[f"{fc['base']:.1%}", f"{r['judge']['evidence_pp']:+.1f}pp", f"{r['macro_pp']:+.1f}pp", f"{fc['prob']:.1%}"],
        connector=dict(line=dict(color="#2a3644")), increasing=dict(marker=dict(color="#3fb68b")),
        decreasing=dict(marker=dict(color="#e5534b")), totals=dict(marker=dict(color="#d4a95a"))))
    wf.update_layout(template="plotly_dark", height=320, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                     margin=dict(l=10, r=10, t=10, b=10), yaxis_title="%")
    st.plotly_chart(wf, use_container_width=True)
    st.caption(f"Base rate: {r['base'].get('note', '')}" + (" · Adjustment was clipped at the ±15pp limit." if fc["clipped"] else ""))
    cols = st.columns(2)
    with cols[0]:
        st.markdown("**Supporting evidence (verified)**")
        for cl in r["verified"][:8]:
            st.markdown(claim_html(cl, docs_by_id), unsafe_allow_html=True)
    with cols[1]:
        st.markdown("**Main uncertainties**")
        for u in r["judge"]["uncertainties"]:
            st.write("•", u)
        for w in r["macro_why"]:
            st.write("•", w)
        bt = r["backtest"]
        if bt.get("available"):
            better = bt["brier"] < bt["coin_brier"]
            st.markdown(f'<div class="card"><h4>Honest accuracy check</h4>Base rate fitted on older data, scored on the '
                        f'last {bt["n"]} trading days: Brier <b class="mono">{bt["brier"]:.3f}</b> vs coin-flip '
                        f'<b class="mono">{bt["coin_brier"]:.3f}</b> → '
                        f'{badge("better than coin" if better else "NOT better than coin", "ok" if better else "warn")}'
                        f'<div class="small">We do not claim calibration. Lower Brier is better.</div></div>',
                        unsafe_allow_html=True)
    st.subheader("Explained simply")
    for k in ("headline", "why", "risks", "trust", "risk_note"):
        st.write(ex[k])
    st.info(ex["disclaimer"])

elif page == "Agent Debate":
    st.header("Agent debate")
    disclaimer()
    cols = st.columns(3)
    for col, ag, color in ((cols[0], r["bull"], "ok"), (cols[1], r["bear"], "bad")):
        with col:
            st.markdown(f'<div class="card"><h4>{badge(ag["agent"].upper(), color)} {len(ag["claims"])} claims</h4>'
                        f'<div class="small">{badge("OPINION", "info")} agent reasoning, not a verified fact</div>'
                        f'{html.escape(ag["argument"])}'
                        + (f'<p><b>Rebuttal to {"Bear" if ag["agent"] == "Bull" else "Bull"}:</b> '
                           f'{html.escape(ag["rebuttal"])}</p>' if ag.get("rebuttal") else "")
                        + f'<div class="small">engine: {html.escape(ag["engine"])}</div></div>',
                        unsafe_allow_html=True)
            for cl in [c for c in r["claims"] if c.agent == ag["agent"]]:
                st.markdown(claim_html(cl, docs_by_id), unsafe_allow_html=True)
    with cols[2]:
        sk = r["skeptic"]
        st.markdown(f'<div class="card"><h4>{badge("SKEPTIC", "warn")} {len(sk["challenges"])} challenges</h4>'
                    f'{html.escape(sk["summary"])}<div class="small">engine: {html.escape(sk["engine"])}</div></div>',
                    unsafe_allow_html=True)
        for ch in sk["challenges"]:
            st.markdown(f'<div class="claim"><b class="mono">{html.escape(ch["claim_id"])}</b> weight ×{ch["weight"]}'
                        f'<div class="r">{html.escape(ch["issue"])}</div></div>', unsafe_allow_html=True)
        for dq in r["quarantined"][:6]:
            st.markdown(f'<div class="claim bad">{badge("KEPT OUT", "bad")} {html.escape(dq.source)}: '
                        f'{html.escape(dq.title[:90])}<div class="r">{html.escape((dq.reasons or [""])[0])}</div></div>',
                        unsafe_allow_html=True)
    jd = r["judge"]
    st.markdown(f'<div class="card" style="border-color:#d4a95a"><h4>{badge("JUDGE", "info")} Final thesis · '
                f'{r["direction"]} · {fc["prob"]:.0%}</h4>{html.escape(jd["thesis"])}<div class="small">Sees only '
                f'VERIFIED claims · cited {len(jd["cited"])} · evidence {jd["evidence_pp"]:+.1f}pp · macro '
                f'{r["macro_pp"]:+.1f}pp · engine {html.escape(jd["engine"])}</div></div>', unsafe_allow_html=True)

elif page == "Evidence & Citations":
    st.header("Citation verification")
    disclaimer()
    a, b, c = st.columns(3)
    a.metric("Verified", len(r["verified"]))
    b.metric("Blocked (hallucination / unsupported)", len(r["blocked"]))
    c.metric("Evidence documents", len(r["docs"]))
    st.markdown(f'{badge("VERIFIED", "ok")} fact checked against its source &nbsp; {badge("BLOCKED", "bad")} '
                f'unsupported or fabricated claim &nbsp; {badge("QUARANTINED", "warn")} unverified source kept out &nbsp; '
                f'{badge("OPINION", "info")} agent reasoning (Agent Debate page)', unsafe_allow_html=True)
    st.caption("Rule: each claim must quote an exact passage from a non-quarantined source; every number in the "
               "claim and quote must exist in that source. Unsourced = hallucination.")
    if r["blocked"]:
        st.subheader("Blocked claims")
        for cl in r["blocked"]:
            st.markdown(claim_html(cl, docs_by_id), unsafe_allow_html=True)
    else:
        st.info("No claims blocked in this run. Use Market Shock Lab → 'Hallucination test' to watch the verifier "
                "catch a fabricated number.")
    st.subheader("All claims")
    st.dataframe(pd.DataFrame([{"ID": c.id, "Agent": c.agent, "Status": c.status, "Claim": c.text,
                                "Source": c.doc_id, "Passage": c.quote, "Match %": round(c.match_score),
                                "Reason": c.reason} for c in r["claims"]]), use_container_width=True, hide_index=True)
    st.subheader("Evidence register")
    st.dataframe(pd.DataFrame([{"ID": d.id, "Tier": d.tier, "Status": d.status, "Source": d.source,
                                "Title": d.title, "Published": d.published, "Retrieved": d.retrieved, "URL": d.url,
                                "Why": "; ".join(d.reasons)} for d in r["docs"]]), use_container_width=True,
                 hide_index=True, column_config={"URL": st.column_config.LinkColumn("URL")})

elif page == "Security Centre":
    st.header("Security Centre")
    disclaimer()
    a, b, c = st.columns(3)
    a.metric("Prompt-injection flags", sum(len(d.security_flags) for d in r["docs"]))
    b.metric("Quarantined documents", len(r["quarantined"]))
    c.metric("Live verification searches", len(r["verification_searches"]))
    st.caption("Defences: (A) source tiers, (B) rumour corroboration & coordinated-hype detection, "
               "(C) instructions inside documents are stripped before any agent sees them and are never executed.")
    for d in r["flagged"]:
        orig = html.escape(d.original_text or d.text)
        for f in d.security_flags:
            snip = html.escape(f["snippet"].strip("'"))
            if snip and snip in orig:
                orig = orig.replace(snip, f'<mark class="inj">{snip}</mark>')
        types = ", ".join(sorted({f["type"] for f in d.security_flags}))
        st.markdown(f'<div class="sec">{badge("SECURITY FLAG", "bad")} <b>{html.escape(d.title)}</b> · '
                    f'{html.escape(d.source)}<div class="small">Detected: {html.escape(types)}</div>'
                    f'<p class="mono" style="font-size:12px">ORIGINAL (audit copy): {orig}</p>'
                    f'<p class="mono" style="font-size:12px">SANITISED (what agents saw): {html.escape(d.text)}</p>'
                    f'</div>', unsafe_allow_html=True)
    if not r["flagged"]:
        st.success("No injected instructions found in this run's evidence.")
    for vs in r["verification_searches"]:
        st.markdown(f'<div class="card"><h4>Verify-first search</h4>Query: <span class="mono">{html.escape(vs["query"])}'
                    f'</span><br>Credible reports found: <b>{vs["credible_reports"]}</b></div>', unsafe_allow_html=True)
        for t in vs["titles"]:
            st.write("•", t)
    st.subheader("Quarantine")
    for d in r["quarantined"]:
        st.markdown(f'<div class="claim bad">{badge("QUARANTINED", "bad")} {badge("tier " + str(d.tier), "warn")} '
                    f'<b>{html.escape(d.source)}</b>: {html.escape(d.title[:140])}'
                    f'<div class="r">{html.escape(" ".join(d.reasons))}</div></div>', unsafe_allow_html=True)

elif page == "Portfolio & Risk":
    st.header("Paper portfolio & risk")
    disclaimer()
    lim = r["limits"]
    w = r["weights"]
    sectors = {c["ticker"]: c["sector"] for c in r["candidates"]}
    a, b, c, d = st.columns(4)
    a.metric("Invested (paper)", f"{sum(w.values()):.0%}", f"cash {1 - sum(w.values()):.0%}",
             delta_color="off", delta_arrow="off")
    b.metric("Risk score", f"{r['risk']['score']}/100", r["risk"]["label"], delta_color="off", delta_arrow="off")
    dd = r["drawdown"]
    c.metric("Current drawdown", f"{dd['current_drawdown']:.1%}", f"limit {lim['max_drawdown']:.0%}",
             delta_color="off", delta_arrow="off")
    d.metric("Max drawdown (1y backtest)", f"{dd['max_drawdown']:.1%}")
    if dd["breached"]:
        st.error("Drawdown limit breached → gross exposure halved automatically.")
    cols = st.columns(2)
    with cols[0]:
        if w:
            dfw = pd.DataFrame({"Stock": list(w), "Weight": [v * 100 for v in w.values()]}).sort_values("Weight")
            fig = go.Figure(go.Bar(x=dfw["Weight"], y=dfw["Stock"], orientation="h", marker_color="#d4a95a"))
            fig.add_vline(x=lim["max_position"] * 100, line_dash="dash", line_color="#e5534b",
                          annotation_text="10% cap")
            fig.update_layout(template="plotly_dark", height=340, title="Allocation (% of capital)",
                              paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", margin=dict(l=10, r=10, t=40, b=10))
            st.plotly_chart(fig, use_container_width=True)
        else:
            st.info("No stock currently has >50% probability of beating the index → 100% cash.")
    with cols[1]:
        sec = {}
        for k, v in w.items():
            sec[sectors.get(k, "?")] = sec.get(sectors.get(k, "?"), 0) + v * 100
        if sec:
            fig = go.Figure(go.Bar(x=list(sec), y=list(sec.values()), marker_color="#58a6ff"))
            fig.add_hline(y=lim["max_sector"] * 100, line_dash="dash", line_color="#e5534b", annotation_text="30% sector cap")
            fig.update_layout(template="plotly_dark", height=340, title="Sector exposure (%)",
                              paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", margin=dict(l=10, r=10, t=40, b=10))
            st.plotly_chart(fig, use_container_width=True)
    st.subheader("Stress tests (estimated P&L on total capital)")
    sdf = pd.DataFrame({"Scenario": list(r["stress"]), "P&L %": list(r["stress"].values())})
    fig = go.Figure(go.Bar(x=sdf["P&L %"], y=sdf["Scenario"], orientation="h", marker_color="#e5534b"))
    fig.update_layout(template="plotly_dark", height=260, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                      margin=dict(l=10, r=10, t=10, b=10))
    st.plotly_chart(fig, use_container_width=True)
    eq = r["equity"]
    if len(eq) > 2:
        fig = go.Figure(go.Scatter(x=eq.index, y=eq.values, line=dict(color="#3fb68b")))
        fig.update_layout(template="plotly_dark", height=240, title="Current weights back-tested over 1 year (illustrative)",
                          paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(fig, use_container_width=True)
    st.subheader("Universe forecasts")
    st.dataframe(pd.DataFrame([{"Ticker": c["ticker"], "Name": c["name"], "Sector": c["sector"],
                                "P(beat Nifty)": round(c["prob"], 3), "Volatility": round(c["vol"], 3),
                                "Beta": round(c["beta"], 2), "Weight": round(w.get(c["ticker"], 0), 3)}
                               for c in r["candidates"]]), use_container_width=True, hide_index=True)
    st.write(ex["risk_note"])

elif page == "Market Shock Lab":
    st.header("Market Shock Lab")
    disclaimer()
    st.caption("Every item added here goes through the full pipeline: security scan → credibility & corroboration → "
               "agent debate → citation verification → forecast → portfolio. Nothing is hard-coded.")
    cols = st.columns(4)
    for i, (label, fn) in enumerate(SCENARIOS.items()):
        if cols[i].button(label, use_container_width=True):
            st.session_state.feed = st.session_state.feed + fn(r["name"])
            run(r["ticker"])
            st.rerun()
    if cols[3].button("D · Hallucination test (red-team)", use_container_width=True):
        st.session_state.red_team = True
        run(r["ticker"])
        st.session_state.red_team = False
        st.rerun()
    prev = st.session_state.prev
    if prev and prev["ticker"] == r["ticker"]:
        a, b, c, d = st.columns(4)
        a.metric("Forecast", f"{fc['prob']:.1%}", f"{(fc['prob'] - prev['forecast']['prob']) * 100:+.1f} pp")
        b.metric("Quarantined", len(r["quarantined"]), len(r["quarantined"]) - len(prev["quarantined"]),
                 delta_color="off")
        c.metric("Security flags", len(r["flagged"]), len(r["flagged"]) - len(prev["flagged"]), delta_color="off")
        d.metric("Blocked claims", len(r["blocked"]), len(r["blocked"]) - len(prev["blocked"]), delta_color="off")
        why = list(r["macro_why"])
        ev_delta = r["judge"]["evidence_pp"] - prev["judge"]["evidence_pp"]
        if abs(ev_delta) > 0.05:
            why.append(f"Verified-evidence adjustment changed by {ev_delta:+.1f} pp "
                       f"({prev['judge']['evidence_pp']:+.1f} → {r['judge']['evidence_pp']:+.1f}).")
        why += [f"New verified {c.agent} claim from the feed [{c.id}]: {c.text}" for c in r["verified"]
                if c.doc_id in docs_by_id and docs_by_id[c.doc_id].user_submitted]
        why += [f"Kept out: {d.source} — {(d.reasons or [''])[0]}" for d in r["quarantined"] if d.user_submitted]
        why += [f"Security flag: instructions stripped from '{d.title}'." for d in r["flagged"] if d.user_submitted]
        if not why:
            why = ["No change: no new verified evidence. Rumours and injected text cannot move the forecast."]
        st.markdown('<div class="card"><h4>Why the analysis changed (or didn\'t)</h4>' +
                    "".join(f"<p>• {html.escape(x)}</p>" for x in why) + "</div>", unsafe_allow_html=True)
    st.subheader("Add your own feed item")
    with st.form("custom", clear_on_submit=True):
        t = st.text_input("Headline / title")
        s = st.text_input("Source name (e.g. Reserve Bank of India, Mint, Twitter user)")
        u = st.text_input("URL (optional — domain determines credibility tier)")
        x = st.text_area("Text", height=120)
        if st.form_submit_button("Add to feed & rerun analysis") and x.strip():
            st.session_state.feed = st.session_state.feed + [{"title": t, "source": s or "User submitted", "url": u,
                                                              "text": x}]
            run(r["ticker"])
            st.rerun()
    st.subheader(f"Live feed ({len(st.session_state.feed)})")
    for i, it in enumerate(st.session_state.feed):
        d = docs_by_id.get(f"F{i+1}")
        status = d.status if d else "—"
        st.markdown(f'<div class="claim {"ok" if status == "ACCEPTED" else "bad"}">{badge(status, "ok" if status == "ACCEPTED" else "bad")} '
                    f'<b>{html.escape(it.get("source", ""))}</b>: {html.escape(it.get("title", ""))}'
                    f'<div class="r">{html.escape(" ".join(d.reasons) if d else "")}</div></div>', unsafe_allow_html=True)
    if st.session_state.feed and st.button("Clear feed & rerun"):
        st.session_state.feed = []
        run(r["ticker"])
        st.rerun()

elif page == "Settings":
    st.header("Settings")
    lim = st.session_state.limits
    with st.form("limits"):
        mp = st.slider("Max single-stock allocation", 0.02, 0.25, lim.max_position, 0.01)
        ms = st.slider("Max sector allocation", 0.10, 0.60, lim.max_sector, 0.05)
        md = st.slider("Drawdown limit (halve exposure if breached)", 0.05, 0.40, lim.max_drawdown, 0.01)
        if st.form_submit_button("Apply & rerun"):
            st.session_state.limits = RiskLimits(max_position=mp, max_sector=ms, max_drawdown=md)
            run(r["ticker"])
            st.rerun()
    p = provider()
    st.markdown(f"**LLM provider:** `{p['name']}` · model `{p['model']}`")
    st.caption("Set GEMINI_API_KEY or OPENAI_API_KEY (+OPENAI_BASE_URL/OPENAI_MODEL) in the environment or "
               "Streamlit secrets. Without a key the desk runs fully on transparent rule-based agents.")
    st.markdown("**Data sources:** Yahoo Finance via yfinance (end-of-day / delayed NSE prices, fundamentals, news) · "
                "Google News RSS (India) · user-submitted live feed.")
    disclaimer()
