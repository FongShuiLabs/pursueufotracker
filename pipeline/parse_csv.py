"""Stage 0.5: parse the war.gov uap-csv.csv into a full manifest (~161 entries).

Reads _scratch/uap-csv.csv (downloaded from
https://www.war.gov/Portals/1/Interactive/2026/UFO/uap-csv.csv via curl_cffi).

For each row:
- Slugifies title -> id
- Maps Type column (PDF/VID/IMG) to manifest type
- Maps Agency to FBI/DoD/NASA/STATE
- For VID type: queries DVIDS API to get MP4 URL, captions, thumbnail
- Default-scores using rubric heuristics based on type + agency
- Writes audience.* fields from the CSV description

Replaces the prior hand-curated 13-entry manifest with the real ~161-entry one.
The hand-curated scoring components are PRESERVED for files whose IDs match.
"""
from __future__ import annotations
import csv
import json
import io
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from curl_cffi import requests
from tqdm import tqdm

from .config import MANIFEST_PATH, ROOT, ensure_dirs


CSV_PATH = ROOT / "_scratch" / "uap-csv.csv"
DVIDS_KEY = "key-68bb60d16b35e"
DVIDS_HEADERS = {"Referer": "https://www.war.gov/UFO/", "Origin": "https://www.war.gov"}

AGENCY_MAP = {
    "FBI": "FBI",
    "Department of War": "DoD",
    "NASA": "NASA",
    "Department of State": "STATE",
    # Added with PURSUE Release 02 (May 22 2026):
    "Central Intelligence Agency": "CIA",
    "Office of the Director of National Intelligence": "ODNI",
    "Department of Energy": "DOE",
    # Added with PURSUE Release 03 (June 12 2026). The CSV now uses the short
    # "CIA" label alongside the long form (the 18-file CIA-UAP-0XX expansion),
    # plus two new agency strings: an IC analysis (ICA) and a cross-government
    # correspondence file (USG).
    "CIA": "CIA",
    "Intelligence Community Agency": "ICA",
    "U.S. Government": "USG",
    # Drop 05 (2026-08-07) introduced this label; war.gov files it as EOP-UAP-D001.
    "Executive Office of the President": "EOP",
    # Drop 06 (2026-09-18) introduced this label; war.gov files it as LLE-UAP-*.
    "Local Law Enforcement": "LLE",
    # Release 09 (2026-12-11) introduced both: FAA-UAP-D001..D012 (SkyWatch incident
    # reports) and NARA-UAP-D001..D002 (George W. Bush Presidential Library records).
    "Federal Aviation Administration": "FAA",
    "National Archives and Records Administration": "NARA",
}

TYPE_MAP = {
    "PDF": "pdf",
    "VID": "video",
    "IMG": "image",
    # "AUD" (audio) files are hosted on DVIDS as video MP4s (audio-only stream).
    # Map to "video" so they resolve a DVIDS URL and render in the player.
    # Before this was added (2026-06-10), AUD fell through to "pdf" and lost
    # its DVIDS resolution - which silently broke the flagship Gemini 7 audio.
    "AUD": "video",
}

# Agencies that share the "intel" category (intelligence-community + DOE
# nuclear-program records, distinct from military mission reports). New in
# Release 02 - 5 files in this category for the May 22 disclosure.
INTEL_AGENCIES = {"CIA", "ODNI", "DOE", "ICA", "USG", "EOP", "LLE", "FAA", "NARA"}

# Hard Rule #1: a published file page never changes URL. The id is a slug of the
# title, so when war.gov retitles a row that is already live the id would move
# (and post-ingest hard-fails on the vanished id). Pin the war.gov ID (first
# token of the Title column) to the live page id. Keys must be IDs that appear
# on exactly one CSV row (not FBI-UAP-D014, which war.gov uses twice).
PINNED_IDS = {
    # 2026-10-23: "Range Fouler Debrief, Japan, 2023" retitled "..., Arabian Gulf, 2023"
    "DOW-UAP-D042": "dow-uap-d042-range-fouler-debrief-japan-2023",
}

# A date war.gov's CSV gets plainly wrong, shown corrected on our pages. Keyed on the
# exact bad value, so a fix on war.gov's side retires the entry. The CSV mirror stays
# byte-exact and /uap-data-csv's revision table discloses each one.
INCIDENT_DATE_CORRECTIONS = {
    # 2026-10-26 reformat turned 5/24/62 into 5/24/2962; the row's title says May 24, 1962.
    ("NASA-UAP-D013", "5/24/2962"): "5/24/1962",
    # Releases 08/09: a bare year typed into a spreadsheet date cell is read as a day
    # serial and shown as a 1905 date (serial 1957 = 5/10/1905, 2020 = 7/12/1905,
    # 2023 = 7/15/1905, 2026 = 7/18/1905). Each row's own title gives the year.
    ("DOW-UAP-D165", "7/15/05"): "2023",
    ("DOW-UAP-D201", "5/10/05"): "1957",
    ("DOW-UAP-D276", "7/18/05"): "2026",
    ("DOW-UAP-PR166", "7/12/05"): "2020",
    ("DOW-UAP-PR168", "7/18/05"): "2026",
    ("DOW-UAP-PR169", "7/15/05"): "2023",
    # Release 08: 12/10/26 is a date in the year of release; the title says December 2010.
    ("DOW-UAP-D186", "12/10/26"): "December, 2010",
}


def _expand_two_digit_year(d: str) -> str:
    """war.gov's CSV went back to two-digit years on 2026-12-11 ("1/18/57"), after
    using four digits since 2026-10-26. Expand m/d/yy to m/d/yyyy so file pages keep
    the dates they already show. No incident can be in the future, so a yy above the
    current year's two digits is 19yy and anything else is 20yy."""
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2})", d)
    if not m:
        return d
    mm, dd, yy = m.groups()
    century = 1900 if int(yy) > datetime.now(timezone.utc).year % 100 else 2000
    return f"{mm}/{dd}/{century + int(yy)}"


def _slugify(s: str) -> str:
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:80]


def _category(agency: str, title: str, vtitle: str) -> str:
    t = (title + " " + (vtitle or "")).lower()
    if "apollo" in t or "nasa" in t:
        return "apollo" if "apollo" in t else "nasa"
    if agency == "FBI":
        return "fbi"
    if agency == "STATE":
        return "state"
    if agency in INTEL_AGENCIES:
        return "intel"
    if "composite" in t or "sketch" in t:
        return "composite"
    return "military"


def _default_score(type_: str, agency: str, redacted: bool) -> dict:
    """Conservative default rubric values when we don't have richer info."""
    sensor = {"pdf": "eyewitness_only", "video": "single_sensor_military",
              "image": "photographic"}.get(type_, "eyewitness_only")
    witness = {"FBI": "federal_agent", "DoD": "military_personnel",
               "NASA": "astronaut", "STATE": "civilian_credentialed",
               "CIA": "federal_agent", "ODNI": "federal_agent",
               "DOE": "federal_agent", "LLE": "law_enforcement",
               }.get(agency, "civilian_credentialed")
    # A local-police officer's phone video is a consumer-camera capture, not a
    # military sensor. Scoring it single_sensor_military (80) would overstate it
    # against the published rubric, so it takes the photographic tier (55).
    if agency == "LLE" and type_ == "video":
        sensor = "photographic"
    return {
        "components": {
            "sensor_quality": sensor,
            "witness_credibility": witness,
            "corroboration": "single_witness_instrument",
            "kinematic_anomaly": "no_kinematic_data",
            "mundane_explanation_available": "weak_mundane_candidate",
            "official_disposition": "open_after_review" if not redacted else "unresolved_no_review",
        }
    }


def _fetch_dvids(video_id: str) -> dict | None:
    if not video_id or not video_id.strip().isdigit():
        return None
    url = f"https://api.dvidshub.net/asset?api_key={DVIDS_KEY}&id=video:{video_id.strip()}"
    try:
        r = requests.get(url, impersonate="chrome131", headers=DVIDS_HEADERS, timeout=20)
        if r.status_code == 200:
            return json.loads(r.content).get("results") or None
    except Exception as e:
        print(f"  DVIDS fail {video_id}: {e}")
    return None


def _pick_mp4(dvids: dict) -> str | None:
    files = dvids.get("files") or []
    if not files:
        return None
    # Prefer the highest quality 1920x1080
    candidates = [f for f in files if f.get("type") == "video/mp4"]
    if not candidates:
        return None
    candidates.sort(key=lambda f: (f.get("size", 0)), reverse=True)
    return candidates[0].get("src")


# War.gov introduces new agency labels between drops (memory: the CSV schema
# evolves per drop). Anything not in AGENCY_MAP silently becomes "OTHER", which
# the post-ingest guard treats as the junk-scrape signature - so an unmapped but
# perfectly legitimate agency would read as pipeline corruption on drop day.
# Collect them and say so out loud instead.
_UNMAPPED_AGENCIES: set[str] = set()


def report_unmapped_agencies() -> set[str]:
    if _UNMAPPED_AGENCIES:
        print("  !! UNMAPPED AGENCY LABELS from war.gov: "
              + ", ".join(sorted(repr(a) for a in _UNMAPPED_AGENCIES)))
        print("     These became agency=OTHER and WILL hard-fail "
              "`preflight post-ingest`.")
        print("     Fix: add them to AGENCY_MAP in pipeline/parse_csv.py, "
              "then re-run the parse.")
    return set(_UNMAPPED_AGENCIES)


def _normalize_type(s: str) -> str:
    return TYPE_MAP.get(s.strip().upper(), "pdf")


def _existing_manifest() -> dict:
    """Preserve curated scores from the previous manifest if IDs match."""
    if not MANIFEST_PATH.exists():
        return {}
    try:
        prev = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        return {f["id"]: f for f in prev.get("files", [])}
    except Exception:
        return {}


def run() -> None:
    ensure_dirs()
    if not CSV_PATH.exists():
        print(f"  CSV not found at {CSV_PATH}")
        return
    text = CSV_PATH.read_text(encoding="utf-8-sig", errors="replace")
    # Map by column NAME, not position. war.gov added a leading "Featured"
    # column in the Drop 03 schema (2026-06-12), which shifted every positional
    # field by one and silently corrupted the parse (every file became
    # agency=OTHER, type=pdf). DictReader is robust to column additions and
    # reordering. drop_check.py is the guard that surfaces such drops.
    reader = csv.DictReader(io.StringIO(text))
    data = [r for r in reader if any((v or "").strip() for v in r.values())]
    print(f"  CSV: {len(data)} entries")

    prev_by_id = _existing_manifest()
    files: list[dict] = []
    seen_ids: set[str] = set()

    for row in tqdm(data, desc="parsing", unit="row"):
        # Read by column name (robust to the Drop 03 schema's added columns).
        def col(*names: str) -> str:
            for n in names:
                if row.get(n) is not None:
                    return (row[n] or "").strip()
            return ""
        redaction = col("Redaction")
        release_date = col("Release Date")
        title = col("Title")
        type_raw = col("Type")
        video_pairing = col("Video Pairing")
        pdf_pairing = col("PDF Pairing")
        description = col("Description Blurb", "Description")
        dvids_id = col("DVIDS Video ID")
        video_title = col("Video Title")
        agency_raw = col("Agency")
        incident_date = col("Incident Date")
        incident_date = INCIDENT_DATE_CORRECTIONS.get((title.split(",")[0].strip(), incident_date), incident_date)
        incident_date = _expand_two_digit_year(incident_date.strip())
        incident_location = col("Incident Location")
        pdf_link = col("PDF | Image Link", "PDF/Image Link", "PDF Link")
        modal_image = col("Modal Image")

        type_ = _normalize_type(type_raw)
        agency = AGENCY_MAP.get(agency_raw.strip(), "OTHER")
        if agency == "OTHER" and agency_raw.strip():
            _UNMAPPED_AGENCIES.add(agency_raw.strip())
        redacted = redaction.strip().upper() == "TRUE"

        # ID: use video title for videos, file title for others
        title_for_id = (video_title or title).strip()
        base_id = _slugify(title_for_id) or _slugify(f"{agency}-{type_}-{len(files)}")
        base_id = PINNED_IDS.get(title.split(",")[0].strip(), base_id)
        fid = base_id
        n = 1
        while fid in seen_ids:
            n += 1
            fid = f"{base_id}-{n}"
        seen_ids.add(fid)

        # source_url and local_path candidates
        source_url = pdf_link.strip() or None
        thumb_url = modal_image.strip() or None

        # Default geo
        place = incident_location.strip() if incident_location.strip() not in ("", "N/A") else None
        geo = {"lat": None, "lng": None, "place": place}

        # Default date
        date_event = incident_date.strip() if incident_date.strip() not in ("", "N/A") else None

        # Build entry, preserving curated score if id matches
        prev = prev_by_id.get(fid) or {}
        score = prev.get("score") or _default_score(type_, agency, redacted)

        # Convert the CSV's "Release Date" column ("5/8/26", "5/22/26", ...) to
        # ISO "2026-05-08" / "2026-05-22". Default to Release 01 if missing/malformed
        # so legacy entries do not lose their previously-correct date.
        rd = release_date.strip()
        date_released = "2026-05-08"
        m_rd = re.match(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", rd)
        if m_rd:
            mm, dd, yy = m_rd.groups()
            yyyy = yy if len(yy) == 4 else ("20" + yy)
            date_released = f"{yyyy}-{int(mm):02d}-{int(dd):02d}"

        entry = {
            "id": fid,
            "title": title_for_id or title.strip() or fid,
            "category": _category(agency, title, video_title),
            "agency": agency,
            "type": type_,
            "date_event": date_event,
            "date_released": date_released,
            "source_url": source_url,
            "pending_verification": False,
            "local_path": None,        # set after download stage
            "size_bytes": None,
            "sha256": None,
            "redacted": redacted,
            "summary": description.strip(),
            "score": score,
            "extracted": {"text_path": None, "transcript_path": None, "thumbnail_path": None},
            "geo": geo,
            "thumbnail_url": thumb_url,
            "csv_raw_title": title,
        }

        # Video specifics: hit DVIDS for the MP4 URL + captions + thumbnail
        if type_ == "video" and dvids_id.strip():
            entry["dvids_video_id"] = dvids_id.strip()
            dv = _fetch_dvids(dvids_id)
            if dv:
                mp4 = _pick_mp4(dv)
                if mp4:
                    entry["video_url"] = mp4
                cc = (dv.get("closed_caption_urls") or {})
                if cc.get("webvtt"):
                    entry["caption_vtt_url"] = cc["webvtt"]
                if cc.get("srt"):
                    entry["caption_srt_url"] = cc["srt"]
                if dv.get("thumbnail", {}).get("url"):
                    entry["thumbnail_url"] = dv["thumbnail"]["url"]
                if dv.get("duration"):
                    entry["duration"] = dv["duration"]
                entry["dvids_page_url"] = dv.get("url")
            time.sleep(0.15)  # be polite to DVIDS API

        # Carry forward fields that LATER stages produce. parse-csv rebuilds
        # each entry from the CSV alone, so without this a standalone re-parse
        # silently wipes them - verified 2026-08-12: it dropped all 15 video
        # transcripts, 189 extracted-text paths, 118 thumbnails, and every
        # mirror_url. `run all` re-derives them, but a targeted re-parse (which
        # is exactly what fixing an AGENCY_MAP entry calls for) does not.
        # `extracted` is always rebuilt as an all-None skeleton here, so merge
        # per sub-key rather than only filling a missing key.
        _prev_ex = prev.get("extracted") or {}
        if _prev_ex:
            for _sk, _sv in _prev_ex.items():
                if _sv is not None and entry.get("extracted", {}).get(_sk) is None:
                    entry.setdefault("extracted", {})[_sk] = _sv
        # sha256/local_path/size_bytes come from the download stage and parse-csv
        # sets them to None for EVERY row - losing sha256 would silently void the
        # site's whole "SHA-256 verified against war.gov" claim.
        # Except when the row now points at a different file: then the old bytes,
        # hash and size describe the wrong file, and the download stage would
        # keep them (its cache check compares the local file with this size).
        # Dropping them forces a fresh download and hash. (DOW-UAP-D042,
        # 2026-10-23: new URL, different bytes, same page count and text.)
        _relinked = (prev.get("source_url") or "") != (entry.get("source_url") or "")
        for _k in ("mirror_url", "audience", "sha256", "local_path", "size_bytes"):
            if _relinked and _k in ("sha256", "local_path", "size_bytes"):
                continue
            if entry.get(_k) is None and prev.get(_k) is not None:
                entry[_k] = prev[_k]
        files.append(entry)

    manifest = {
        "generated_at": "2026-05-09T20:00:00Z",
        "rubric_version": "1.0",
        "_note": "Real manifest parsed from war.gov/Portals/1/Interactive/2026/UFO/uap-csv.csv. Video URLs sourced from DVIDS public API.",
        "files": files,
    }
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  wrote manifest: {len(files)} entries -> {MANIFEST_PATH}")
    report_unmapped_agencies()
    # Quick stats
    from collections import Counter
    types = Counter(f["type"] for f in files)
    agencies = Counter(f["agency"] for f in files)
    redacted = sum(1 for f in files if f["redacted"])
    videos_with_url = sum(1 for f in files if f.get("video_url"))
    print(f"  types: {dict(types)}")
    print(f"  agencies: {dict(agencies)}")
    print(f"  redacted: {redacted}")
    print(f"  videos with MP4 URL: {videos_with_url}")


if __name__ == "__main__":
    run()
