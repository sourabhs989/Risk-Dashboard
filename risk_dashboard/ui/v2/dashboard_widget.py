"""
Reusable dashboard widget shell — card layout for analytics modules.

Regions: shell → header → context strip → body → footer.
Streamlit-native; no drag-drop. Keeps future layout changes localized.
"""
from __future__ import annotations

from typing import Any, Callable, List, Optional

# Calm, modular shell (aligned with V2 dark theme)
_SHELL_STYLE = (
    "border: 1px solid rgba(255,255,255,0.1); border-radius: 14px; "
    "background: linear-gradient(180deg, rgba(255,255,255,0.05) 0%, rgba(255,255,255,0.02) 100%); "
    "box-shadow: 0 4px 24px rgba(0,0,0,0.35); margin-bottom: 1.25rem; overflow: hidden;"
)
_HEADER_PAD = "padding: 14px 18px 10px 18px; border-bottom: 1px solid rgba(255,255,255,0.08);"
_CONTEXT_PAD = "padding: 8px 18px; background: rgba(0,0,0,0.2); border-bottom: 1px solid rgba(255,255,255,0.06);"
_BODY_PAD = "padding: 12px 18px 18px 18px;"
_FOOTER_PAD = "padding: 8px 18px 12px 18px; border-top: 1px solid rgba(255,255,255,0.06); font-size: 0.8rem; opacity: 0.82;"


def render_dashboard_widget(
    st: Any,
    *,
    title: str,
    subtitle: Optional[str] = None,
    header_right_html: Optional[str] = None,
    badges: Optional[List[str]] = None,
    context_lines: Optional[List[str]] = None,
    body: Optional[Callable[[], None]] = None,
    footer_html: Optional[str] = None,
) -> None:
    """
    One bounded widget card. body() renders chart/table/KPI content inside the shell.
    header_right_html: optional compact controls (e.g. date inputs) — keep narrow.
    """
    badges = badges or []
    context_lines = context_lines or []
    st.markdown(f'<div style="{_SHELL_STYLE}">', unsafe_allow_html=True)

    # Header
    right = header_right_html or ""
    sub = (
        f'<div style="font-size:0.88rem;opacity:0.85;margin-top:4px;">{subtitle}</div>'
        if subtitle
        else ""
    )
    badge_html = ""
    if badges:
        parts = [
            f'<span style="font-size:0.7rem;padding:2px 8px;border-radius:8px;background:rgba(96,165,250,0.15);color:#93c5fd;margin-right:6px;">{b}</span>'
            for b in badges
        ]
        badge_html = '<div style="margin-top:8px;">' + "".join(parts) + "</div>"
    st.markdown(
        f'<div style="{_HEADER_PAD}">'
        f'<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;">'
        f'<div style="min-width:0;flex:1;">'
        f'<div style="font-size:1.05rem;font-weight:650;color:#e5e7eb;letter-spacing:-0.02em;">{title}</div>'
        f"{sub}{badge_html}</div>"
        f'<div style="flex-shrink:0;">{right}</div></div></div>',
        unsafe_allow_html=True,
    )

    # Context strip
    if context_lines:
        lines = " · ".join(context_lines)
        st.markdown(
            f'<div style="{_CONTEXT_PAD}"><span style="font-size:0.78rem;color:#9ca3af;">{lines}</span></div>',
            unsafe_allow_html=True,
        )

    st.markdown(f'<div style="{_BODY_PAD}">', unsafe_allow_html=True)
    if body:
        body()
    st.markdown("</div>", unsafe_allow_html=True)

    if footer_html:
        st.markdown(f'<div style="{_FOOTER_PAD}">{footer_html}</div>', unsafe_allow_html=True)

    st.markdown("</div>", unsafe_allow_html=True)
