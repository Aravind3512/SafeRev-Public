"""Read-only public Streamlit interface; no collection or execution authority."""

import os
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import streamlit as st

from saferev.operations.contracts import FAMILIES, PublicSnapshot, PublishedRecord
from saferev.operations.publication import read_snapshot, read_supabase_snapshot

NAMES = {"NWS": "NWS Weather", "IPAWS": "FEMA Emergency Archive", "GTFS": "MBTA Transit",
         "WZDX": "Iowa Work Zones"}
SOURCE_INFO = {
    "NWS": ("Weather warnings and advisories", "https://www.weather.gov/documentation/services-web-alerts"),
    "IPAWS": ("Delayed archive, not live emergency dispatch", "https://www.fema.gov/emergency-managers/practitioners/integrated-public-alert-warning-system"),
    "GTFS": ("Boston-area transit service alerts", "https://www.mbta.com/alerts"),
    "WZDX": ("Iowa road work and traffic restrictions", "https://511ia.org/"),
}
PAGES = ("Overview", "Alert explorer", "Change details", "Methods & results", "Processing status")
PAGE_NAMES = dict(zip(PAGES, ("Overview", "Browse alerts", "What changed", "Research & methods", "System status"), strict=True))
STATUS = {"PENDING": "Awaiting analysis", "RUNNING": "Processing", "APPLIED": "Change recorded",
          "PRESERVED": "Prior state preserved", "DEFERRED": "Decision deferred",
          "REJECTED": "Proposal rejected", "FAILED": "Processing failed"}
JUDGMENTS = ("All fields", "Proposed change", "Proposed preservation", "Deferred", "Not assessed")


def _load(path: str, url: str, key: str) -> PublicSnapshot:
    # Preserve the presentation release's explicit local-snapshot precedence.
    if path:
        return read_snapshot(Path(path))
    if url or key:
        return read_supabase_snapshot(url, key)
    return PublicSnapshot(generated_at=datetime.now(UTC))


cached_load = cast(Callable[[str, str, str], PublicSnapshot],
                   st.cache_data(ttl=60, show_spinner=False)(_load))


def _time(value: datetime | None) -> str:
    return value.astimezone(UTC).strftime("%b %d, %Y · %H:%M UTC") if value else "Not available"


def _status(record: PublishedRecord) -> str:
    return STATUS[record.status]


def _filter(records: Sequence[PublishedRecord], families: Sequence[str], query: str,
            status: str = "All statuses") -> list[PublishedRecord]:
    term = query.strip().casefold()
    return sorted((r for r in records if r.family in families
                   and (status == "All statuses" or r.status == status)
                   and (not term or term in (r.headline + " " + r.native_id).casefold())),
                  key=lambda r: (r.source_time, r.collected_at, r.job_id), reverse=True)


def _rows(record: PublishedRecord, judgment: str = "All fields") -> list[dict[str, str]]:
    keys = (set(record.prior) | set(record.source_fields) | set(record.recorded)
            | set(record.changed) | set(record.preserved) | set(record.deferred))
    rows = []
    for key in sorted(keys):
        proposed = ("Proposed change" if key in record.changed else
                    "Proposed preservation" if key in record.preserved else
                    "Deferred" if key in record.deferred else "Not assessed")
        if judgment != "All fields" and judgment != proposed:
            continue
        rows.append({"Field": key.replace("_", " ").capitalize(),
                     "Previous": record.prior.get(key, "Not established"),
                     "Source update": record.source_fields.get(key, "Not supplied"),
                     "Recorded state": record.recorded.get(key, "Not established"),
                     "Proposal": proposed})
    return rows


def _go(page: str, job_id: str | None = None, family: str | None = None) -> None:
    st.session_state.public_page = page
    if family is not None:
        st.session_state.public_sources = [family]
        st.session_state.public_search = ""
        st.session_state.public_status = "All statuses"
    if job_id is not None:
        st.session_state.public_record = job_id
        st.session_state.public_status = "All statuses"


def _clear_filters() -> None:
    st.session_state.public_sources = list(FAMILIES)
    st.session_state.public_search = ""
    st.session_state.public_status = "All statuses"


def _empty(snapshot: PublicSnapshot, records: Sequence[PublishedRecord]) -> bool:
    if not snapshot.records:
        st.info("No data has been published yet. This does not mean there are no alerts at the original sources.")
        st.button("Check publication status", key="empty_status", on_click=_go,
                  args=("Processing status",))
        return True
    if not records:
        st.info("No published versions match these filters.")
        st.button("Clear filters", key="empty_reset", on_click=_clear_filters)
        return True
    return False


def _source_cards(snapshot: PublicSnapshot) -> None:
    st.subheader("Source coverage")
    st.caption("Configured sources · counts refer only to the current published snapshot, not live feed health.")
    for offset in (0, 2):
        for col, family in zip(st.columns(2), FAMILIES[offset:offset + 2], strict=True):
            with col:
                with st.container(border=True):
                    st.markdown(f"**{NAMES[family]}**")
                    st.caption(SOURCE_INFO[family][0])
                    records = [r for r in snapshot.records if r.family == family]
                    st.metric("Published versions", len(records))
                    latest = max((r.collected_at for r in records), default=None)
                    st.caption("Latest retained collection: " + _time(latest))
                    if not records:
                        st.caption("No published coverage yet; feed availability unknown.")
                    a, b = st.columns(2)
                    a.button("Browse", key=f"source_{family}", on_click=_go,
                             args=("Alert explorer", None, family), width="stretch")
                    b.link_button("Source website", SOURCE_INFO[family][1], width="stretch")


def _record_card(record: PublishedRecord, key: str) -> None:
    with st.container(border=True):
        st.caption(f"{NAMES[record.family]} · {_status(record)} · {record.lifecycle.title()}")
        st.text(record.headline or "Untitled source version")
        st.caption("Source: " + _time(record.source_time))
        if record.status == "APPLIED":
            changed = [k.replace("_", " ") for k in sorted(set(record.recorded) | set(record.prior))
                       if record.recorded.get(k) != record.prior.get(k)]
            st.text("Recorded changes: " + (", ".join(changed) or "None shown"))
        elif record.changed:
            st.caption("Proposed changes only; see the recorded state in details.")
        st.button("View change details", key=key, on_click=_go,
                  args=("Change details", record.job_id))


def _overview(snapshot: PublicSnapshot, records: list[PublishedRecord]) -> None:
    st.title("Understand what changed.")
    st.write("SafeRev compares versions of public alerts and explains which information was changed, preserved or left uncertain.")
    a, b = st.columns(2)
    a.button("Browse published alerts", type="primary", key="hero_browse", on_click=_go,
             args=("Alert explorer",), width="stretch")
    b.button("How SafeRev works", key="hero_methods", on_click=_go,
             args=("Methods & results",), width="stretch")
    if not snapshot.records:
        st.info("No data has been published yet. Source collection and model processing are configured separately. Original sources remain authoritative.")
    elif not records:
        st.info("No versions match the current sidebar filters. Source coverage below is unfiltered.")
    st.caption("Current filtered view · source coverage below is unfiltered")
    a, b, c = st.columns(3)
    a.metric("Published versions in view", len(records))
    b.metric("Awaiting or processing", sum(r.status in {"PENDING", "RUNNING"} for r in records))
    c.metric("Sources represented", f"{len({r.family for r in records})} / 4")
    _source_cards(snapshot)
    st.subheader("Latest published versions")
    if not records:
        st.caption("Nothing to inspect in this view yet. Browse the original source websites above.")
    for i, r in enumerate(records[:5]):
        _record_card(r, f"recent_{i}")
    if len(records) > 5:
        st.button("See all matching versions", key="more_records", on_click=_go,
                  args=("Alert explorer",))


def _explorer(snapshot: PublicSnapshot, records: list[PublishedRecord]) -> None:
    st.title("Browse alerts")
    st.write("Find a retained source version, then open its change details and original source.")
    if _empty(snapshot, records):
        return
    sort = st.selectbox("Sort by", ("Newest source time", "Newest collection time", "Oldest source time"), key="public_sort")
    if sort == "Newest collection time":
        records = sorted(records, key=lambda r: r.collected_at, reverse=True)
    elif sort == "Oldest source time":
        records = list(reversed(records))
    st.caption(f"{len(records)} matching versions · times shown in UTC")
    view = st.radio("Display", ("List", "Table"), horizontal=True, key="public_view")
    if view == "Table":
        st.dataframe([{"Source": NAMES[r.family], "Title": r.headline, "Source ID": r.native_id,
                       "Status": _status(r), "Source time": _time(r.source_time),
                       "Collected": _time(r.collected_at), "Analyzed": _time(r.analyzed_at)}
                      for r in records], hide_index=True, width="stretch")
        ids = {r.job_id: r for r in records}
        selected = st.selectbox("Choose a version to inspect", list(ids),
                                format_func=lambda x: f"{NAMES[ids[x].family]} · {ids[x].headline[:80]} · {_time(ids[x].source_time)}",
                                key="table_choice")
        st.button("Open selected version", type="primary", key="table_open", on_click=_go,
                  args=("Change details", selected))
    else:
        pages = (len(records) + 9) // 10
        page = st.selectbox("Page", list(range(1, pages + 1)), key="public_list_page") if pages > 1 else 1
        for i, r in enumerate(records[(page - 1) * 10:page * 10]):
            _record_card(r, f"browse_{page}_{i}")


def _detail(record: PublishedRecord) -> None:
    st.caption(f"{NAMES[record.family]} · {record.lifecycle.title()} · {_status(record)}")
    st.text(record.headline or "Untitled source version")
    if record.archived:
        st.info("IPAWS archive · publication is delayed. Not a live emergency dispatch feed.")
    a, b, c = st.columns(3)
    a.caption("Source time")
    a.write(_time(record.source_time))
    b.caption("Collected by SafeRev")
    b.write(_time(record.collected_at))
    c.caption("Analysis time")
    c.write(_time(record.analyzed_at))
    st.link_button("Open original source", record.source_url)
    if record.status in {"DEFERRED", "REJECTED", "FAILED", "PENDING", "RUNNING"}:
        st.info("Do not treat proposed changes as recorded or verified facts. Inspect the actual recorded state below.")
    compare, decision, provenance = st.tabs(["Field comparison", "Analysis & verification", "Source & evidence"])
    with compare:
        st.caption("Previous = retained prior state; Source update = observed fields; Recorded state = guarded system outcome. Proposal is not an approval.")
        judgment = st.selectbox("Show fields", JUDGMENTS, key="public_judgment")
        rows = _rows(record, judgment)
        if rows:
            st.dataframe(rows, hide_index=True, width="stretch")
        else:
            st.info("No fields match this selection.")
    with decision:
        st.subheader("Annotation")
        st.text(record.reason or "No annotation published")
        st.subheader("Separate verification")
        st.write(record.verification.title() if record.verification else "Not completed")
        if record.verification_reason:
            st.text(record.verification_reason)
        st.caption("Agreement between model passes is not independent proof of accuracy. Original source information remains authoritative.")
    with provenance:
        st.caption("Source identifier")
        st.text(record.native_id)
        st.caption("Source scope")
        if record.scope:
            st.json(record.scope)
        else:
            st.caption("No scope fields supplied.")
        with st.expander("Full published record (JSON)"):
            st.json(record.model_dump(mode="json"))
        st.download_button("Download this public record", record.model_dump_json(indent=2),
                           file_name="saferev-record.json", mime="application/json", key="download_record")


def _changes(snapshot: PublicSnapshot, records: list[PublishedRecord]) -> None:
    st.title("What changed")
    st.write("Compare previous information, the source update and the final recorded state.")
    if _empty(snapshot, records):
        return
    ids = {r.job_id: r for r in records}
    if st.session_state.get("public_record") not in ids:
        st.session_state.public_record = next(iter(ids))
    selected = st.selectbox("Select retained version", list(ids), key="public_record",
                            format_func=lambda x: f"{NAMES[ids[x].family]} · {ids[x].headline[:80]} · {_time(ids[x].source_time)}")
    record = ids[selected]
    _detail(record)
    st.subheader("Retained version history")
    history = sorted((r for r in snapshot.records if r.entity_key == record.entity_key
                      and r.family == record.family), key=lambda r: r.source_time)
    st.caption("Only published versions are shown; this may not be a complete source history.")
    st.dataframe([{"Source time": _time(r.source_time), "Collected": _time(r.collected_at),
                   "Status": _status(r), "Proposed changes": ", ".join(r.changed) or "None"}
                  for r in history], hide_index=True, width="stretch")


def _methods(snapshot: PublicSnapshot) -> None:
    st.title("Research & methods")
    st.write("Research question: Can language models understand what an update actually changes?")
    st.caption("Goal: record supported revisions while preserving unaffected information and deferring uncertain decisions.")
    for i, (name, desc) in enumerate((
        ("Collect & retain", "Keep source identity, timestamps and original evidence."),
        ("Identify a revision", "Compare source versions and check context and scope."),
        ("Propose field judgments", "An LLM suggests which fields change, stay or need more context."),
        ("Verify separately", "A separate model pass reviews the proposed judgment."),
        ("Guard & publish", "Host checks control what can be recorded; publish a sanitized view.")), 1):
        with st.container(border=True):
            st.markdown(f"**{i:02d} · {name}**")
            st.write(desc)
    st.subheader("Study methods")
    st.dataframe([{"Method": n, "Purpose": d} for n, d in (
        ("Preserve all", "Measure changes missed by retaining old facts"),
        ("Metadata only", "Compare explicit identity and fields"),
        ("Direct prompting", "Request a decision directly"),
        ("Structured guarded revision", "Annotation, separate verification and host checks"),
        ("Replace all (offline)", "Compare aggressive replacement in isolation"))], hide_index=True, width="stretch")
    st.info("Study results: " + snapshot.study_status.replace("_", " "))
    st.caption("Authored controls and model agreement do not measure independent semantic accuracy.")


def _processing(snapshot: PublicSnapshot, origin: str) -> None:
    st.title("System status")
    st.write("Publication, collection and model processing are independent. The dashboard cannot launch jobs or change the queue.")
    st.info("This presentation release has no continuous collection or active GPU schedule configured in the public app.")
    a, b = st.columns(2)
    a.metric("Runtime qualification", snapshot.qualification.replace("_", " ").title())
    b.metric("Study status", snapshot.study_status.replace("_", " ").title())
    st.caption("Qualification is limited to the admitted runtime and scope, not a safety certification.")
    st.write("Publication backend: " + origin)
    st.write("Snapshot generated: " + (_time(snapshot.generated_at) if origin != "Not configured" else "Not available"))
    st.subheader("Published source coverage")
    st.dataframe([{"Source": NAMES[f], "Published versions": sum(r.family == f for r in snapshot.records),
                   "Last retained collection": _time(max((r.collected_at for r in snapshot.records if r.family == f), default=None)),
                   "Live feed health": "Not reported"} for f in FAMILIES], hide_index=True, width="stretch")
    st.subheader("Published processing outcomes")
    st.dataframe([{"Outcome": label, "Versions": sum(r.status == code for r in snapshot.records)}
                  for code, label in STATUS.items()], hide_index=True, width="stretch")
    st.caption("These counts describe the published snapshot, not the live private queue or Nova scheduler.")


def render_public() -> None:
    st.set_page_config(page_title="SafeRev · Public alert intelligence", page_icon="◈", layout="wide")
    # Native controls and theme; no source text is interpolated into HTML.
    st.html("""<style>
      .block-container {max-width:1200px;padding-top:2rem;padding-bottom:3rem;}
      h1,h2,h3 {letter-spacing:-.025em;}
    </style>""")
    with st.sidebar:
        st.title("SafeRev")
        st.caption("Public alert intelligence · Research platform")
        page = st.radio("Workspace", PAGES, format_func=lambda x: PAGE_NAMES[x], key="public_page")
        st.divider()
        with st.expander("Alert filters", expanded=page in {"Alert explorer", "Change details"}):
            families = st.multiselect("Source families", FAMILIES, default=list(FAMILIES),
                                      format_func=lambda f: NAMES[f], key="public_sources")
            query = st.text_input("Search alerts", placeholder="Title or source identifier", key="public_search")
            status = st.selectbox("Processing status", ["All statuses", *STATUS],
                                  format_func=lambda s: STATUS.get(s, s), key="public_status")
            st.button("Reset filters", key="reset_filters", on_click=_clear_filters)
        st.caption("Read-only · not an emergency notification service.")
        st.button("Refresh view", help="Reload the view. Published data may be cached for up to 60 seconds.", key="refresh_view")
    path = os.environ.get("SAFEREV_PUBLIC_SNAPSHOT", "")
    url = os.environ.get("SAFEREV_PUBLIC_SUPABASE_URL", "")
    key = os.environ.get("SAFEREV_PUBLIC_SUPABASE_KEY", "")
    origin = "Published file" if path else "Hosted projection" if url or key else "Not configured"
    mode = os.environ.get("SAFEREV_PUBLIC_MODE", "live")
    try:
        snapshot = cached_load(path, url, key)
        if mode != "preview" and any(r.material == "AUTHORED" for r in snapshot.records):
            raise ValueError("Live mode cannot display authored data as real operation")
        if snapshot.qualification != "QUALIFIED" and any(
            r.material == "OPERATIONAL_CAPTURE" and r.analyzed_at is not None for r in snapshot.records
        ):
            raise ValueError("Analyzed operational results require runtime qualification")
    except Exception:
        st.title("Published data unavailable")
        st.warning("Published data is unavailable or could not be verified. No replacement results were generated.")
        st.caption("Refresh the view after the publication issue is resolved. Original sources remain authoritative.")
        for family in FAMILIES:
            st.link_button(NAMES[family], SOURCE_INFO[family][1])
        return
    if any(r.material == "AUTHORED" for r in snapshot.records):
        st.warning("AUTHORED SOFTWARE PREVIEW · No live collection, LLM annotation or separate LLM verification ran.")
    st.caption("SAFEREV / " + PAGE_NAMES[page].upper())
    if origin != "Not configured":
        st.caption("Published snapshot · " + _time(snapshot.generated_at))
    else:
        st.caption("No publication backend configured")
    if snapshot.total_records > len(snapshot.records):
        st.caption(f"Showing {len(snapshot.records)} published versions of {snapshot.total_records} retained.")
    records = _filter(snapshot.records, families, query, status)
    if page == "Overview":
        _overview(snapshot, records)
    elif page == "Alert explorer":
        _explorer(snapshot, records)
    elif page == "Change details":
        _changes(snapshot, records)
    elif page == "Methods & results":
        _methods(snapshot)
    else:
        _processing(snapshot, origin)
    st.divider()
    st.caption("SafeRev · Academic research prototype. Original source links remain authoritative; not an official alerting service.")
