"""Read-only public Streamlit shell. It never imports stores or dispatch workers."""

import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import streamlit as st

from saferev.operations.contracts import FAMILIES, PublicSnapshot, PublishedRecord
from saferev.operations.publication import read_snapshot, read_supabase_snapshot

NAMES = {"NWS": "Weather", "IPAWS": "Emergency archive", "GTFS": "Transit", "WZDX": "Road work"}
PAGES = ("Overview", "Alert explorer", "Change details", "Methods & results", "Processing status")


def _load(path: str, url: str, key: str) -> PublicSnapshot:
    if path:
        return read_snapshot(Path(path))
    if url or key:
        return read_supabase_snapshot(url, key)
    return PublicSnapshot(generated_at=datetime.now(UTC))


cached_load = cast(
    Callable[[str, str, str], PublicSnapshot], st.cache_data(ttl=60, show_spinner=False)(_load)
)


def _detail(record: PublishedRecord) -> None:
    st.caption(
        f"{NAMES[record.family]} · {record.native_id} · {record.lifecycle} · {record.status}"
    )
    st.text(record.headline)
    if record.archived:
        st.info("IPAWS archive · source publication is delayed; this is not a live IPAWS feed.")
    left, middle, right = st.columns(3)
    left.caption("SOURCE TIME")
    left.write(record.source_time.astimezone(UTC).strftime("%b %d, %H:%M UTC"))
    middle.caption("COLLECTED")
    middle.write(record.collected_at.astimezone(UTC).strftime("%b %d, %H:%M UTC"))
    right.caption("ANALYZED")
    right.write(
        record.analyzed_at.astimezone(UTC).strftime("%b %d, %H:%M UTC")
        if record.analyzed_at
        else "Pending"
    )
    rows = [
        {
            "Field": key.replace("_", " ").capitalize(),
            "Before": record.prior.get(key, "Not established"),
            "Source now": record.source_fields.get(key, "Not supplied"),
            "Recorded": record.recorded.get(key, "Not established"),
            "Judgment": "Changed"
            if key in record.changed
            else "Preserved"
            if key in record.preserved
            else "Deferred"
            if key in record.deferred
            else "Not assessed",
        }
        for key in sorted(set(record.prior) | set(record.source_fields) | set(record.deferred))
    ]
    st.dataframe(rows, hide_index=True, width="stretch")
    st.write("Annotation")
    st.text(record.reason)
    st.write("Separate verification: " + (record.verification or "Not completed"))
    if record.verification_reason:
        st.text(record.verification_reason)
    st.link_button("Open original source", record.source_url)
    with st.expander("Source scope and traceable record"):
        st.json(record.model_dump(mode="json"))


def render_public() -> None:
    st.set_page_config(page_title="SafeRev · Understand what changed", page_icon="◈", layout="wide")
    st.html("""<style>
      .stApp {background:#f7f9fb;color:#142638;}
      .block-container {max-width:1280px;padding-top:2.8rem;}
      [data-testid="stSidebar"] {background:#edf3f6;}
      h1,h2,h3 {letter-spacing:-.025em;color:#142638;}
      [data-testid="stMetric"] {background:#fff;border-radius:12px;padding:18px;}
      .stButton > button[kind="primary"] {background:#087f8c;border-color:#087f8c;}
    </style>""")
    with st.sidebar:
        st.title("◈ SafeRev")
        st.caption("Understand what an update changes.")
        st.divider()
        page = st.radio("Explore", PAGES, label_visibility="collapsed", key="public_page")
        st.divider()
        families = st.multiselect(
            "Source families",
            FAMILIES,
            default=list(FAMILIES),
            format_func=lambda f: NAMES[f],
            key="public_sources",
        )
        query = st.text_input(
            "Find an alert", placeholder="Title or source ID", key="public_search"
        )
        st.caption("Research platform · original source links remain authoritative.")
    st.caption("CAN LANGUAGE MODELS UNDERSTAND WHAT AN UPDATE CHANGES?")
    st.title(page)
    mode = os.environ.get("SAFEREV_PUBLIC_MODE", "live")
    try:
        snapshot = cached_load(
            os.environ.get("SAFEREV_PUBLIC_SNAPSHOT", ""),
            os.environ.get("SAFEREV_PUBLIC_SUPABASE_URL", ""),
            os.environ.get("SAFEREV_PUBLIC_SUPABASE_KEY", ""),
        )
        if mode != "preview" and any(r.material == "AUTHORED" for r in snapshot.records):
            raise ValueError("Live mode cannot display authored data as real operation")
        if snapshot.qualification != "QUALIFIED" and any(
            r.material == "OPERATIONAL_CAPTURE" and r.analyzed_at is not None
            for r in snapshot.records
        ):
            raise ValueError("Analyzed operational results require runtime qualification")
    except Exception:
        st.warning(
            "Published data is unavailable or could not be verified. "
            "No replacement results were generated."
        )
        return
    if any(r.material == "AUTHORED" for r in snapshot.records):
        st.warning(
            "AUTHORED SOFTWARE PREVIEW · No live collection, LLM annotation "
            "or separate LLM verification ran."
        )
    records = [
        r
        for r in snapshot.records
        if r.family in families and (query.lower() in (r.headline + " " + r.native_id).lower())
    ]
    if not snapshot.records:
        st.info(
            "No data has been published yet. "
            "Source collection and model processing are configured separately."
        )
    if snapshot.total_records > len(snapshot.records):
        st.caption(
            f"Showing {len(snapshot.records)} latest versions of {snapshot.total_records} retained."
        )
    if page == "Overview":
        st.markdown("### A clearer view of changing information")
        st.write("Follow source updates, see what changed and keep uncertainty visible.")
        a, b, c = st.columns(3)
        a.metric("Retained versions in this view", len(records))
        b.metric("Awaiting analysis", sum(r.status in {"PENDING", "RUNNING"} for r in records))
        c.metric("Source families represented", len({r.family for r in records}))
        st.subheader("Recent changes")
        for record in records[:6]:
            with st.container(border=True):
                st.caption(f"{NAMES[record.family]} · {record.status}")
                st.text(record.headline)
                st.write("Changed fields: " + (", ".join(record.changed) or "No completed change"))
        st.caption(
            "Source time, collection time and analysis time are shown separately in Change details."
        )
    elif page == "Alert explorer":
        st.dataframe(
            [
                {
                    "Source": NAMES[r.family],
                    "Source ID": r.native_id,
                    "Title": r.headline,
                    "Processing": r.status,
                    "Collected UTC": r.collected_at.isoformat(),
                    "Analyzed UTC": r.analyzed_at.isoformat() if r.analyzed_at else "Pending",
                }
                for r in records
            ],
            hide_index=True,
            width="stretch",
        )
    elif page == "Change details":
        if records:
            selected = st.selectbox(
                "Retained source version",
                records,
                format_func=lambda r: f"{r.family} · {r.native_id} · {r.source_time:%H:%M}",
            )
            _detail(selected)
            st.subheader("Retained version timeline")
            st.dataframe(
                [
                    {
                        "Source time": r.source_time.isoformat(),
                        "Status": r.status,
                        "Changed fields": ", ".join(r.changed),
                    }
                    for r in records
                    if r.entity_key == selected.entity_key
                ],
                hide_index=True,
            )
    elif page == "Methods & results":
        st.subheader("Change the supported facts. Preserve the rest.")
        st.write(
            "Annotation proposes field judgments. Separate verification checks the candidate "
            "against the original evidence. Host checks control whether a change is recorded."
        )
        st.dataframe(
            [
                {"Method": name, "Purpose": purpose}
                for name, purpose in (
                    ("Preserve all", "Measure changes missed by retaining every old fact"),
                    ("Metadata only", "Compare explicit identity and field values"),
                    ("Direct prompting", "Request the supported decision directly"),
                    (
                        "Structured guarded revision",
                        "Separate annotation, verification and host checks",
                    ),
                    ("Replace all — offline", "Measure aggressive replacement in isolation"),
                )
            ],
            hide_index=True,
            width="stretch",
        )
        st.info("Study results: " + snapshot.study_status.replace("_", " "))
        st.caption(
            "Authored controls and model agreement do not measure independent semantic accuracy."
        )
    else:
        st.subheader("Collection and GPU processing run independently")
        st.write(
            "This presentation release has no continuous collection or active GPU schedule. "
            "Any analyzed result came from one separately admitted finite run."
        )
        st.info("Runtime qualification: " + snapshot.qualification.replace("_", " "))
        st.write("Public projection generated: " + snapshot.generated_at.isoformat())
        st.dataframe(
            [
                {"Outcome": status, "Versions": sum(r.status == status for r in records)}
                for status in sorted({r.status for r in records})
            ],
            hide_index=True,
        )
        st.caption(
            "Waiting, failed and deferred outcomes are retained. "
            "This page cannot launch jobs or change the queue."
        )
