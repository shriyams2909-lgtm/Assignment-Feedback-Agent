"""Custom CSS for the Streamlit app: professional blue and white EdTech theme."""

CSS = """
<style>
:root { --brand: #1f5fbf; --brand-dark: #174a96; --ink: #1d2433; --muted: #5b6577;
        --card: #ffffff; --line: #dbe5f3; --soft: #f3f7fd; }
.block-container { padding-top: 1.4rem; max-width: 1280px; }
h1, h2, h3 { color: var(--brand-dark); letter-spacing: -0.01em; }
section[data-testid="stSidebar"] { background: var(--soft); border-right: 1px solid var(--line); }
.app-title { font-size: 1.35rem; font-weight: 700; color: var(--brand-dark); margin-bottom: 0.2rem; }
.app-sub { color: var(--muted); font-size: 0.85rem; margin-bottom: 1rem; }
.metric-card { background: var(--card); border: 1px solid var(--line); border-radius: 14px;
               padding: 14px 16px; box-shadow: 0 1px 2px rgba(20,40,80,0.04); }
.metric-label { color: var(--muted); font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em; }
.metric-value { color: var(--ink); font-size: 1.6rem; font-weight: 700; }
.panel { background: var(--card); border: 1px solid var(--line); border-radius: 14px; padding: 16px 18px;
         margin-bottom: 14px; }
.badge { display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: 0.75rem; font-weight: 600; }
.badge-blue { background: #e4eefb; color: var(--brand-dark); }
.badge-green { background: #e3f6ea; color: #1d7a3d; }
.badge-amber { background: #fff3d6; color: #8a5a00; }
.badge-red { background: #fde4e4; color: #a12626; }
.badge-grey { background: #eceff4; color: #4a5263; }
.notice { border-left: 4px solid var(--brand); background: var(--soft); padding: 10px 14px; border-radius: 8px;
          color: var(--ink); font-size: 0.9rem; margin-bottom: 12px; }
.notice-warn { border-left-color: #d89a1c; background: #fff9ec; }
.login-card { max-width: 420px; margin: 6vh auto 0 auto; background: var(--card); border: 1px solid var(--line);
              border-radius: 18px; padding: 28px 28px 20px 28px; box-shadow: 0 8px 24px rgba(20,40,80,0.08); }
</style>
"""


def badge(text: str, kind: str = "blue") -> str:
    return f'<span class="badge badge-{kind}">{text}</span>'


def metric_card(label: str, value) -> str:
    return (f'<div class="metric-card"><div class="metric-label">{label}</div>'
            f'<div class="metric-value">{value}</div></div>')
