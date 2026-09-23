"""Keep widget state in the URL so filters/sorting survive a page refresh.

Streamlit's session state lives and dies with the browser session: pressing F5
starts a fresh session and every widget falls back to its default. The calendar
sidebar already encodes its selection in query params (``?mode=month&y=..``),
so the rest of the dashboard uses the same single source of truth.

Usage::

    on_change = bind("sort_field", "sort", "时间")
    st.selectbox("排序", options=[...], key="sort_field", on_change=on_change)

Values equal to the default are removed from the URL, so an untouched dashboard
keeps a clean address bar.
"""

from __future__ import annotations

from typing import Any, Callable, Sequence

import streamlit as st


def set_param(param: str, value: Any, default: Any = None) -> None:
    """Write a single query param, dropping it when it equals the default."""
    if value is None or value == "" or value == default:
        st.query_params.pop(param, None)
    else:
        if isinstance(value, bool):
            value = int(value)
        st.query_params[param] = str(value)


def bind(
    key: str,
    param: str,
    default: Any,
    cast: Callable[[str], Any] = str,
) -> Callable[[], None]:
    """Seed ``st.session_state[key]`` from the URL and return an on_change writer.

    A malformed or stale param silently falls back to ``default`` instead of
    blowing up the page.
    """
    if key not in st.session_state:
        raw = st.query_params.get(param)
        if raw is None:
            st.session_state[key] = default
        else:
            try:
                st.session_state[key] = cast(raw)
            except (ValueError, TypeError):
                st.session_state[key] = default

    def _write() -> None:
        set_param(param, st.session_state[key], default)

    return _write


def bind_choice(
    key: str,
    param: str,
    options: Sequence[Any],
    default: Any,
    cast: Callable[[str], Any] = str,
) -> Callable[[], None]:
    """Like :func:`bind`, but a value outside ``options`` falls back to default.

    Guards against URLs that reference an option which no longer exists (e.g. a
    category that was renamed), which would otherwise raise inside the widget.
    """
    writer = bind(key, param, default, cast)
    if st.session_state[key] not in options:
        st.session_state[key] = default
    return writer


def parse_bool(raw: str) -> bool:
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}
