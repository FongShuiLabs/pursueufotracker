"""Stage 9: render generated/files/<id>.html, RSS, sitemap, timeline.json, map.json.

Uses Jinja2 templates from templates/. Per-file pages embed:
- title, agency, category, dates
- type-specific viewer (PDF iframe, <video> with VTT track, <img>)
- download button with size + sha256
- score breakdown with each component contribution
- transcript or first-page text preview
- Open Graph meta pointing to generated/og-cards/<id>.png
"""
from __future__ import annotations
import html
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .config import (
    MANIFEST_PATH, ROOT, GEN_FILES, GEN_TIMELINE, GEN_MAP, GEN_FEED,
    TEMPLATES_DIR, SITE_NAME, SITE_URL, SITE_DESCRIPTION, ensure_dirs,
    AMAZON_AFFILIATE_TAG, BUY_ME_COFFEE_USERNAME, PATREON_USERNAME,
    ENABLE_ADS, ADSENSE_CLIENT_ID,
)
from .build_categories import CATEGORIES
from .records import agency_display, is_reference_record as _is_reference_record
from .subscribe import subscribe_html

# One block rendered into every file page (see pipeline/subscribe.py; flips to a
# live email form when ESP_PROVIDER/ESP_HANDLE are set in config).
_subscribe_block = subscribe_html("page")


_AGENCY_PROSE = {
    "DoD": "the Department of War", "FBI": "the FBI", "NASA": "NASA", "CIA": "the CIA",
    "STATE": "the State Department", "DOE": "the Department of Energy", "ODNI": "ODNI",
    "ICA": "the Intelligence Community", "USG": "the federal government",
    "EOP": "the Executive Office of the President",
    "LLE": "local law enforcement",
    "FAA": "the FAA", "NARA": "the National Archives",
}

_AGENCY_BARE = {
    "DoD": "Department of War", "FBI": "FBI", "NASA": "NASA", "CIA": "CIA",
    "STATE": "State Department", "DOE": "Department of Energy", "ODNI": "ODNI",
    "ICA": "Intelligence Community", "USG": "federal government",
    "EOP": "Executive Office of the President",
    "LLE": "Local Law Enforcement",
    "FAA": "FAA", "NARA": "National Archives",
}


def _agency_display(f: dict) -> str:
    return agency_display(f.get("agency") or "")


def _agency_prose(f: dict) -> str:
    """Article-inclusive form for use as a subject/object: 'the FBI', 'NASA'."""
    return _AGENCY_PROSE.get(f.get("agency"), f.get("agency") or "the releasing agency")


def _agency_bare(f: dict) -> str:
    """Article-free form for noun-adjective use: 'FBI personnel', 'this file from Department of War'."""
    return _AGENCY_BARE.get(f.get("agency"), f.get("agency") or "the releasing agency")


def _file_date_prose(f: dict) -> str:
    d = f.get("date_event") or f.get("date_released") or ""
    return d


def _pick(f: dict, variants: list[str]) -> str:
    """Deterministic (not random - stable across rebuilds) variant selection
    keyed on the file's own id, so re-running the pipeline doesn't churn text."""
    idx = sum(ord(c) for c in f.get("id", "")) % len(variants)
    return variants[idx]


def _explain_sensor_single_military(f: dict) -> str:
    ag = _agency_prose(f)
    variants = [
        f"Captured by a single U.S. military sensor platform (typically infrared, occasionally short-wave infrared or dual EO+IR), aboard a mission aircraft or operational platform under {ag}. Instrumented, time-stamped, and recoverable. Lower than a multi-sensor capture only because cross-modality confirmation is the rubric's higher bar.",
        f"This file from {ag} is a single-sensor military capture - one instrumented platform, one modality, time-stamped and recoverable rather than a witness account. The rubric scores it below a multi-sensor capture because cross-modality confirmation (the same object seen by two independent sensor types at once) is the higher bar on this axis, and that confirmation isn't present here.",
    ]
    return _pick(f, variants)


def _explain_sensor_photographic(f: dict) -> str:
    ag = _agency_prose(f)
    if f.get("type") == "video":
        # Reached by moving-image files scored at the photographic tier (the LLE
        # phone clips and the 1952 Tremonton film): every other video scores on an
        # instrumented-sensor tier. Without this branch the still-photograph
        # wording below would be false for a video.
        variants = [
            "Moving-image footage recorded on a camera rather than an instrumented military sensor platform. The rubric's photographic tier sits below instrumented military capture because a camera's footage offers no calibrated sensor data or second modality to help rule out artifacts. Unlike a still photograph, moving footage does preserve how the object moved over time.",
            f"A moving-image capture from {ag} recorded on a camera, not an instrumented sensor platform. On the sensor-quality axis the rubric scores that below military sensor capture, since the footage cannot be cross-checked against a second instrument, though it does show motion over time in a way a single frame cannot.",
        ]
        return _pick(f, variants)
    variants = [
        f"Captured as a still photograph rather than a time-series sensor capture. The rubric scores still photography below instrumented sensor capture because a still image lacks temporal context and cross-modality confirmation - both of which weight heavily against artifact and noise explanations. This particular photograph comes from {ag}.",
        f"A still-photograph capture from {ag}, not a time-series sensor record. On the sensor-quality axis, a single frame carries less evidentiary weight than instrumented, time-stamped capture, because it can't show how the object behaved before or after the shutter opened - the temporal context that helps rule out artifacts.",
    ]
    return _pick(f, variants)


def _explain_sensor_eyewitness(f: dict) -> str:
    ag = _agency_prose(f)
    if f.get("type") == "video":
        # Audio recordings are stored as type "video" (audio-only MP4 on DVIDS).
        variants = [
            "An audio recording of a spoken account, not an instrumented capture of an event. The lowest tier in the rubric's sensor axis: nothing in the recording can be cross-checked against a second instrument. That says nothing about the speaker's credibility, which is scored on a separate axis.",
            f"This is a recorded spoken account released by {ag}, so it sits on the rubric's lowest sensor-quality tier: no camera, sensor, or instrument captured an event. The tier reflects the medium only, not the speaker's credibility.",
        ]
        return _pick(f, variants)
    variants = [
        f"Reported by a witness with no instrumented record. The lowest tier in the rubric's sensor axis. Eyewitness perception in field conditions, even when the witness is highly credentialed, scores below capture by any instrumented modality. This report reached the federal record through {ag}.",
        f"No sensor, camera, or instrument backs this observation - it is testimony, relayed through {ag}, and scored on the rubric's lowest sensor-quality tier for that reason. That doesn't bear on the witness's credibility (a separate axis); it reflects only that nothing beyond human perception recorded the event.",
    ]
    return _pick(f, variants)


def _explain_witness_astronaut(f: dict) -> str:
    date = _file_date_prose(f)
    variants = [
        f"Astronaut witness on the official federal record - the highest tier in the rubric's witness-credibility axis. It applies to NASA crew debriefings, mission transcripts, and astronaut interviews across the Mercury, Gemini, and Apollo programs. Witness credibility is only one of six components; the astronaut-witness files that also rank high on the sensor and disposition axes are the eight tied for the archive's top score of 72 - the Gemini 7 Borman audio, the Gordon Cooper interview, and the Apollo 14, 16, and 17 crew debriefings.",
        f"This {date} account comes from an astronaut on the official federal record - NASA's highest-credibility witness tier in the rubric, spanning debriefings and mission transcripts from Mercury through Apollo. It's one of six score components, not a standalone verdict; the astronaut-witness files that also score highest on sensor quality and disposition are the eight tied at the archive's top score of 72.",
    ]
    return _pick(f, variants)


def _explain_witness_military(f: dict) -> str:
    date = _file_date_prose(f)
    fid = f.get("id", "")
    # The stock text below says "operational mission" and points at the AARO infrared
    # cluster. That is false for the Release 06 historical records, so they say what is
    # actually on file.
    if fid.startswith(("dow-uap-pr159-", "dow-uap-d102-", "dow-uap-d103-")):
        return ("The witness, U.S. Navy Chief Warrant Officer Delbert C. Newhouse, was a trained photographer whom the Air Force "
                "assessed as honest and reliable. That is a high witness-credibility tier, ranked in the rubric below astronaut, "
                "trained-aviator, and federal-agent testimony. This axis scores the witness, separately from how the objects were "
                "later interpreted.")
    if fid.startswith(("dow-uap-pr160-", "dow-uap-d154-")):
        return ("The speaker is U.S. Air Force Captain Edward J. Ruppelt, briefing on the service's reorganized investigation of "
                "unidentified flying objects. The rubric scores this axis from the originating service, a high witness-credibility "
                "tier ranked below astronaut, trained-aviator, and federal-agent testimony.")
    if fid.startswith("dow-uap-d105-"):
        return ("The file compiles Air Force Director of Intelligence records from military and other sources rather than one "
                "witness's account. The rubric scores this axis from the originating service, a high witness-credibility tier "
                "ranked below astronaut, trained-aviator, and federal-agent testimony.")
    variants = [
        f"Trained U.S. military personnel reporting from an operational mission context. A high witness-credibility tier, ranked in the rubric below astronaut, trained-aviator, and federal-agent testimony. This is the witness profile shared by the entire AARO-submitted infrared-capture cluster that anchors the 66-point score band.",
        f"Reported by trained U.S. military personnel during an operational mission ({date}) - a high witness-credibility tier, ranked in the rubric below astronaut, trained-aviator, and federal-agent testimony. This profile is shared across the AARO-submitted infrared-capture cluster that anchors the archive's densest scoring band, at 66.",
    ]
    return _pick(f, variants)


def _explain_witness_federal_agent(f: dict) -> str:
    bare = _agency_bare(f)
    variants = [
        f"Federal agency personnel ({bare} investigators or equivalent) recording the report into the federal investigative system. Investigative credentials, but typically operating in a reactive rather than mission-active posture.",
        f"The witness here is {bare} personnel, entering the report into the federal investigative system through standard channels. That's one of the rubric's higher credibility tiers - trained federal investigative staff, weighted level with a trained aviator and below only an astronaut witness - though the posture is reactive (responding to a report) rather than an active operational context.",
    ]
    return _pick(f, variants)


def _explain_witness_civilian(f: dict) -> str:
    ag = _agency_prose(f)
    variants = [
        f"Civilian witness whose report entered the federal record through investigative channels. The rubric weights civilian credentialed witnesses below uniformed personnel because the report enters the federal record at a remove rather than directly from a mission context.",
        f"A civilian account, routed into the federal record via {ag}'s investigative channels rather than an operational mission report. The rubric scores this tier below uniformed personnel specifically because of that remove - the witness wasn't reporting from within a federal mission context when the observation occurred.",
    ]
    return _pick(f, variants)


def _explain_witness_law_enforcement(f: dict) -> str:
    variants = [
        "The witness is a law enforcement officer. The rubric places this tier below trained military personnel and federal agents and above a credentialed civilian: an officer is a trained observer and reporter, but is not describing an event from within an operational mission context. Witness credibility is one of six score components, so this tier speaks to the observer, not to what was observed.",
        "This account comes from a law enforcement officer, which the rubric weights a step below uniformed military personnel and above a credentialed civilian. The weighting reflects training in observation and reporting without the operational mission context that military reports carry. It is one of six score components, not a verdict on the event itself.",
    ]
    return _pick(f, variants)


def _explain_corroboration(f: dict) -> str:
    ag = _agency_prose(f)
    variants = [
        "Single-witness or single-instrument capture. This is the corroboration tier for the overwhelming majority of the PURSUE archive on the released metadata - the rubric records the honest limit of the underlying record rather than inferring multi-witness corroboration that the released summaries do not establish. A small number of files with an independent second witness or instrument score on the multi-witness/multi-instrument tier above this one.",
        f"On corroboration, this file from {ag} - like every single-tier file in the PURSUE archive - is a single-witness or single-instrument capture per the released metadata. The rubric doesn't infer multi-witness confirmation the summaries don't actually establish; this score reflects the honest limit of what was released, not a judgment about the underlying event.",
    ]
    return _pick(f, variants)


def _explain_corroboration_multi(f: dict) -> str:
    variants = [
        "Multi-witness, multi-instrument corroboration - the rubric's highest corroboration tier. More than one witness and more than one capture modality independently describe the same event. That combination sits above the single-witness/single-instrument tier the rest of the archive's files occupy, where the released record supports only one witness or one instrument, not independent confirmation from both.",
        "This file clears the rubric's highest corroboration bar: an independent witness account paired with independently-captured instrumented evidence of the same event, rather than either alone. Most PURSUE files score a tier below this because the released record backs only a single witness or a single instrument - not both, confirming each other.",
    ]
    return _pick(f, variants)


def _explain_kinematic(f: dict) -> str:
    variants = [
        "No kinematic measurements - speed, acceleration, vector - are published in the released file with sufficient precision to score on the kinematic axis. The rubric does not infer kinematic anomaly from narrative observer estimates. Every file in the archive carries this value, which is itself an observation about the disclosure: kinematic-grade telemetry was not part of what was released.",
        "The released file contains no speed, acceleration, or vector data precise enough to score on the kinematic axis - and that's true archive-wide, not specific to this file. The rubric declines to infer kinematic anomaly from a witness's narrative estimate of how fast something moved; that itself says something about what PURSUE actually released: descriptive accounts, not flight-path telemetry.",
    ]
    return _pick(f, variants)


def _explain_mundane(f: dict) -> str:
    variants = [
        "A conventional candidate explanation has been considered but is not dispositive. Every file in the archive scores this way - reflecting that the underlying release metadata systematically caveats strong determinations in either direction. The released summaries warn against reading them as conclusive analytical judgments, and the rubric respects that.",
        "Every file in the archive, including this one, scores this tier: a conventional explanation was considered in the released record but isn't treated as dispositive. That's a pattern in how war.gov's own summaries are written - they consistently hedge against strong conclusions either way - and the rubric takes that hedging at face value rather than resolving it for them.",
    ]
    return _pick(f, variants)


def _explain_disposition_open(f: dict) -> str:
    ag = _agency_prose(f)
    variants = [
        "Released as open after formal review by the originating agency. The file passed through a review process and was published in that posture - a stronger disposition signal than 'unresolved with no review,' because review has occurred and the open status is the agency's published conclusion.",
        f"This file was released as open by {ag} after a formal review process concluded - not simply logged and left pending. That's a stronger disposition signal than 'unresolved, no review': a review actually happened, and remaining open is {ag}'s own published conclusion from it, not an absence of one.",
    ]
    return _pick(f, variants)


def _explain_disposition_unresolved(f: dict) -> str:
    ag = _agency_prose(f)
    variants = [
        "Catalogued as unresolved with no formal review process having concluded. This is the disposition for a large share of the archive's military infrared captures - the reports are logged into the system as unresolved, but no formal review has finalized. The rubric distinguishes this from 'open after review' because the absence of review is itself a status signal.",
        f"This file from {ag} is catalogued as unresolved, with no formal review process having concluded - logged into the system, but not yet finalized by any review. The rubric treats that differently from 'open after review,' because the absence of a completed review is itself part of the file's status, not a placeholder for one.",
    ]
    return _pick(f, variants)


def _explain_disposition_partial(f: dict) -> str:
    variants = [
        "War.gov's own summary of this record describes an official assessment that favors a conventional explanation while also stating that the record could not conclusively resolve the case. The rubric scores that between 'open after review' and 'resolved conventional': an agency reached a view, but the evidence does not settle it.",
        "The released record reports an official conclusion that leans conventional, alongside the statement that the available material cannot conclusively resolve the case. That is neither an open file nor a closed one, so the rubric scores it on its partial-resolution tier.",
    ]
    return _pick(f, variants)


# Program, administrative and reference documents report no observation at all: the
# AAWSAP contract file and its 37 DIRD technical papers (Release 06), a Navy personnel
# record. The encounter explainers above ("testimony relayed through...", "reported by
# trained personnel during an operational mission") would be false for them, so they get
# their own per-axis text. The score itself stays on the rubric defaults so ranking and
# the API remain uniform; the copy simply says what that number is.
def _ref_sensor(f: dict) -> str:
    return ("This file is a reference document, not an observation, so no sensor, camera, or witness captured anything. "
            "The rubric's sensor axis has no not-applicable option, so a document with no instrument record sits on its "
            "lowest tier by default.")


def _ref_witness(f: dict) -> str:
    return (f"There is no witness: this is a document released by {_agency_prose(f)}, not a first-hand account. The rubric "
            "assigns this axis from the originating body, so the value reflects the source of the record, not anyone's testimony.")


def _ref_corroboration(f: dict) -> str:
    return ("Nothing is being corroborated, because the file does not report an event. Like every file in the archive it "
            "takes the rubric's single-source default.")


def _ref_kinematic(f: dict) -> str:
    return ("The file describes no object and no motion, so the kinematic axis takes the archive-wide 'no kinematic data' "
            "default.")


def _ref_mundane(f: dict) -> str:
    return ("Every file in the archive scores this tier. For a document that describes no event it carries no information "
            "about the record at all.")


def _ref_disposition(f: dict) -> str:
    return ("The rubric's default for the file's release status (files released with redactions are catalogued as "
            "unresolved, unredacted ones as open). For a document that reports no event this describes how the file was "
            "released, not anything that happened.")


REFERENCE_EXPLANATIONS = {
    "sensor_quality": _ref_sensor,
    "witness_credibility": _ref_witness,
    "corroboration": _ref_corroboration,
    "kinematic_anomaly": _ref_kinematic,
    "mundane_explanation_available": _ref_mundane,
    "official_disposition": _ref_disposition,
}


CHOICE_EXPLANATIONS = {
    "sensor_quality": {
        "single_sensor_military": _explain_sensor_single_military,
        "photographic": _explain_sensor_photographic,
        "eyewitness_only": _explain_sensor_eyewitness,
    },
    "witness_credibility": {
        "astronaut": _explain_witness_astronaut,
        "military_personnel": _explain_witness_military,
        "federal_agent": _explain_witness_federal_agent,
        "civilian_credentialed": _explain_witness_civilian,
        "law_enforcement": _explain_witness_law_enforcement,
    },
    "corroboration": {
        "single_witness_instrument": _explain_corroboration,
        "multi_witness_multi_instrument": _explain_corroboration_multi,
    },
    "kinematic_anomaly": {
        "no_kinematic_data": _explain_kinematic,
    },
    "mundane_explanation_available": {
        "weak_mundane_candidate": _explain_mundane,
    },
    "official_disposition": {
        "open_after_review": _explain_disposition_open,
        "unresolved_no_review": _explain_disposition_unresolved,
        "partial_resolution": _explain_disposition_partial,
    },
}

TOPIC_PAGES = [
    {"match": lambda f: f["id"] == "nasa-uap-d003a-gemini-7-audio-excerpt-1965",
     "slug": "/borman-incident", "name": "The Borman Incident", "size": 1,
     "anchor": "one of the eight files tied for the archive's top score of 72"},
    {"match": lambda f: f["id"].startswith("65-hs1-834228961-62-hq-83894-"),
     "slug": "/fbi-62-hq-83894", "name": "FBI Case 62-HQ-83894", "size": 18,
     "anchor": "the 18-PDF FBI central case file covering 1947-1968"},
    {"match": lambda f: f["id"] in {"nasa-uap-vm001-apollo-12-1969","nasa-uap-vm002-apollo-12-1969","nasa-uap-vm003-apollo-12-1969","nasa-uap-vm004-apollo-12-1969","nasa-uap-vm005-apollo-12-1969","nasa-uap-d001-apollo-12-transcript-1969"},
     "slug": "/apollo-12-ufo-photos", "name": "Apollo 12 UFO Photos", "size": 6,
     "anchor": "the 6-file Apollo 12 PURSUE cluster"},
    {"match": lambda f: f["id"] in {"nasa-uap-d002-apollo-17-transcript-1972","nasa-uap-d005-apollo-17-crew-debriefing-for-science-1973","nasa-uap-d006-apollo-17-technical-crew-debriefing-1973","nasa-uap-vm006-apollo-17-1972"},
     "slug": "/apollo-17-ufo-records", "name": "Apollo 17 UFO Records", "size": 4,
     "anchor": "the 4-file Apollo 17 PURSUE cluster, including the triangular-formation lunar image and Schmitt light-flash debriefing"},
    {"match": lambda f: f["id"] == "nasa-uap-d023-interview-excerpt-with-astronaut-gordon-cooper-1962",
     "slug": "/gordon-cooper-ufo", "name": "Gordon Cooper on UFOs", "size": 1,
     "anchor": "the 1962 Walter Cronkite interview clip, tied for the archive's highest score at 72"},
    {"match": lambda f: f["id"] in {"nasa-uap-d026-apollo-14-debriefing-1971","nasa-uap-d027-apollo-14-debriefing-continued-1971","nasa-uap-d028-apollo-17-crew-medical-debriefing-1972","nasa-uap-d029-apollo-17-crew-medical-debriefing-continued-1972"},
     "slug": "/astronaut-light-flashes-explained", "name": "The Astronaut Light Flashes", "size": 4,
     "anchor": "the 4-file light-flash cluster - why the archive's top-scoring files are explained science (cosmic rays through the eye), in the crews' own words"},
    {"match": lambda f: f["id"] in {"nasa-uap-d030-sts-80-unidentified-object-image-1-1996","nasa-uap-d031-sts-80-unidentified-object-image-2-1996","nasa-uap-d032-sts-80-unidentified-object-image-3-1996"},
     "slug": "/sts-80-unidentified-object-explained", "name": "The STS-80 Photos, Explained", "size": 3,
     "anchor": "the first Space Shuttle imagery in PURSUE, next to the famous explained UFO case from the same 1996 mission"},
    {"match": lambda f: f["id"] in {"dow-uap-pr116-unresolved-uap-report-atlantic-ocean-2020","dow-uap-d091-range-fouler-debrief-atlantic-ocean-2020"},
     "slug": "/dow-uap-pr116-explained", "name": "DOW-UAP-PR116, Explained", "size": 2,
     "anchor": "the viral Atlantic \"structure\" video read next to its own paired debrief (\"similar to a 'large, somewhat deformed balloon'\")"},
    {"match": lambda f: f["id"] in {"nasa-uap-d024-apollo-16-scientific-debriefing","nasa-uap-d025-apollo-16-scientific-debriefing"},
     "slug": "/apollo-16-ufo", "name": "Apollo 16 and UFOs", "size": 2,
     "anchor": "the two Apollo 16 scientific debriefings (the orbital flash and the 'alien star base' remark), tied for the archive's highest score at 72"},
    {"match": lambda f: f["id"] in {"nasa-uap-d016-preliminary-gemini-4-crew-debriefing-part-i-1965","nasa-uap-d017-preliminary-gemini-4-crew-debriefing-part-ii-1965","nasa-uap-d018-gemini-4-experiment-debriefing-1967"},
     "slug": "/gemini-4-ufo", "name": "Gemini 4 UFO", "size": 3,
     "anchor": "the three classified Gemini 4 debriefings (D016/D017/D018) documenting McDivitt's 1965 encounter with an unidentified orbiting object near Hawaii"},
    {"match": lambda f: f["id"] in {"nasa-uap-d013-mercury-atlas-7-may-24-1962","nasa-uap-d015-astronaut-scientific-debriefings-1962-1963"},
     "slug": "/mercury-fireflies", "name": "John Glenn's Fireflies", "size": 2,
     "anchor": "the classified NASA scientific investigation of Glenn's 1962 'fireflies' sighting and Carpenter's real-time audio confirmation from Mercury Atlas 7"},
    {"match": lambda f: f["id"] == "nasa-uap-d004-apollo-11-technical-crew-debriefing-1969",
     "slug": "/apollo-11-ufo", "name": "Apollo 11 UFO Sightings", "size": 1,
     "anchor": "the classified Apollo 11 Technical Crew Debriefing describing three unexplained observations including the object Buzz Aldrin tracked with a monocular one day from the Moon"},
    {"match": lambda f: f.get("agency") == "STATE",
     "slug": "/diplomatic-uap-cables", "name": "Diplomatic UAP Cables", "size": 9,
     "anchor": "the 9-file State Department PURSUE cluster spanning 1952-2004 embassy cables and policy memoranda, including the two 1963 Bahia, Brazil cables added in Release 05"},
    {"match": lambda f: f["id"] == "cia-uap-002-scientific-advisory-panel-on-unidentified-flying-objects-report-1952",
     "slug": "/robertson-panel", "name": "The Robertson Panel", "size": 1,
     "anchor": "the 1952-53 CIA Scientific Advisory Panel (the Robertson Panel) that recommended an official policy of debunking UFOs"},
    {"match": lambda f: f["id"] == "cia-uap-003-the-central-intelligence-agency-and-overhead-reconnaissance-the-u-2-",
     "slug": "/u-2-ufo-sightings", "name": "U-2 Spy Planes and UFOs", "size": 1,
     "anchor": "the CIA history stating U-2 and OXCART flights accounted for more than half of all UFO reports in the late 1950s and 1960s"},
    {"match": lambda f: f["id"] == "cia-uap-015-project-blue-book-special-report-no-14-analysis-of-reports-of-uniden",
     "slug": "/project-blue-book-special-report-14", "name": "Project Blue Book Special Report No. 14", "size": 1,
     "anchor": "the Air Force's 1955 statistical UFO study (3,201 sightings, 19.7% left unknown)"},
    {"match": lambda f: f["id"] == "cia-uap-d001-intelligence-information-report-ussr-1973",
     "slug": "/cia-uap-d001-1973-ussr", "name": "CIA-UAP-D001 (1973 USSR)", "size": 1,
     "anchor": "the 1973 CIA Intelligence Information Report describing a HUMINT source's observation of a bright green airborne UAP in the Soviet Union"},
    {"match": lambda f: f["id"] == "cia-uap-017-placement-on-high-alert-due-to-perceived-aggressive-foreign-posturin",
     "slug": "/cia-harare-ufo-2008", "name": "CIA Harare Airport UFO (2008)", "size": 1,
     "anchor": "the SECRET/NOFORN CIA report sent to the White House Situation Room in 2008 documenting a disc-shaped object with rotating color-shifting lights over Harare International Airport, Zimbabwe"},
    {"match": lambda f: f["id"] == "cia-uap-016-sightings-of-unidentified-flying-objects-in-ladakh-nepal-sikkim-and-",
     "slug": "/cia-himalayan-ufo-1968", "name": "CIA Himalayan UFO Sightings (1968)", "size": 1,
     "anchor": "the 1968 CIA field intelligence report documenting seven UFO sightings across Ladakh, Nepal, Sikkim and Bhutan, including a field source claim that a metallic disc-shaped object was physically found near Pokhara, Nepal"},
    {"match": lambda f: f["id"] == "cia-uap-011-the-sary-shagan-weapons-testing-range",
     "slug": "/cia-sary-shagan-laser-uap-1973", "name": "Sary Shagan Laser/UAP Report (1973)", "size": 1,
     "anchor": "the 1973 CIA field report on the Soviet Sary Shagan weapons testing range, including rumored laser research and a defector's account of a green aerial phenomenon"},
    {"match": lambda f: f["id"] == "cia-uap-019-australian-dept-of-defense-scientific-and-intel-aspects-of-the-ufo-p",
     "slug": "/australia-1971-blue-book-review", "name": "Australia's 1971 Blue Book Review", "size": 1,
     "anchor": "the 1971 Australian Department of Defence review of the USAF Project Blue Book - a foreign government's independent read on the US UFO program"},
    {"match": lambda f: f["id"] in {"cia-uap-009-unknown-flying-objects-observed-over-budapest","cia-uap-013-report-of-unusual-flying-object-sightings-and-attendant-scientific-a","cia-uap-018-report-of-unusual-flying-object-sightings-and-attendant-scientific-a"},
     "slug": "/cia-budapest-saucer-letter-1955", "name": "The CIA's Budapest Saucer Letter (1955)", "size": 3,
     "anchor": "the CIA's three Hungary files - a 1955 saucer report drawn from a letter between relatives in the USA and Budapest, and the related Budapest sighting reports"},
    {"match": lambda f: f["id"] == "nasa-uap-d007-skylab-technical-crew-debriefing-1973",
     "slug": "/skylab-three-crews-light-observations", "name": "Skylab's Three Crews and the Lights They Couldn't Explain", "size": 1,
     "anchor": "the three Skylab crew technical debriefings (1973-74) describing cosmic-ray retinal flashes, tumbling debris, and an unidentified object"},
    {"match": lambda f: f["id"] in {"nasa-uap-d019-gemini-5-technical-debriefing-part-i-1965","nasa-uap-d020-gemini-5-technical-debriefing-part-ii-1965"},
     "slug": "/gemini-5-snow-debris", "name": "Gemini 5's \"Snow\"", "size": 2,
     "anchor": "the two-part Gemini 5 technical debriefing (1965) in which Gordon Cooper and Pete Conrad described debris and \"snow\" particles around the spacecraft"},
    {"match": lambda f: f["id"] == "nasa-uap-d008-apollo-12-medical-debriefing-tape-12-1969",
     "slug": "/apollo-12-medical-debrief-coronal-discharges", "name": "Apollo 12's \"Coronal Discharges\"", "size": 1,
     "anchor": "the Apollo 12 crew's medical debriefing in which Conrad, Gordon, and Bean were questioned about reported light flashes and \"coronal discharges\" seen with their eyes closed"},
    {"match": lambda f: f.get("agency") == "CIA",
     "slug": "/cia-ufo-files-explained", "name": "CIA UFO Files", "size": 29,
     "anchor": "the 29-file CIA cluster, from 1952 flying-saucer memoranda and the 1953 Robertson Panel to the U-2 history and Cold War sightings"},
    {"match": lambda f: f["id"].startswith("fbi-september-2023-sighting"),
     "slug": "/fbi-2023-uap-investigation", "name": "FBI 2023 UAP Investigation", "size": 4,
     "anchor": "the 4-document FBI investigation cluster from September 2023 - three FD-302 witness interviews and an FBI Lab composite sketch of a bronze metallic cigar-shaped object at a US test site"},
    {"match": lambda f: f["id"].startswith("fbi-uap-"),
     "slug": "/fbi-modern-uap-files", "name": "FBI Modern UAP Files", "size": 48,
     "anchor": "the FBI's modern UAP files: the 2022 Colorado Springs interview and the FBI-authenticated northeastern orb videos"},
    {"match": lambda f: f["id"] == "odni-uap-d001-usper-narrative-senior-usic-official",
     "slug": "/odni-uap-d001-helicopter-encounter", "name": "ODNI-UAP-D001 Helicopter Encounter", "size": 1,
     "anchor": "the senior US intelligence official's first-person helicopter UAP narrative from late 2025, released in PURSUE Release 02"},
    {"match": lambda f: f["id"].startswith("dow-uap-pr") and (f.get("date_released") or "").startswith("2026-05-22"),
     "slug": "/pursue-release-02-pentagon-videos", "name": "Release 02 Pentagon UAP Videos", "size": 51,
     "anchor": "the 51-file DOW-UAP-PR050-PR099 series released in PURSUE Release 02 on May 22, 2026"},
    {"match": lambda f: f.get("agency") == "DOE",
     "slug": "/doe-nuclear-uap-files", "name": "DOE Nuclear UAP Files", "size": 5,
     "anchor": "the 5 Department of Energy files tying the U.S. nuclear weapons complex to UAP (PANTEX, Los Alamos, the Pajarito Astronomers, and a 1949 Los Alamos conference record)"},
    {"match": lambda f: (f.get("score") or {}).get("value") == 66 and (f.get("date_released") or "").startswith("2026-05-08"),
     "slug": "/aaro-unresolved-uap", "name": "AARO Unresolved UAP", "size": 27,
     "anchor": "the 27-file Release-01 AARO unresolved cluster tied at 66 (the score-66 band now spans 111 files across six releases)"},
]


def _topic_page_for(f: dict) -> dict | None:
    """First-match wins (predicates are mutually exclusive by construction)."""
    for tp in TOPIC_PAGES:
        try:
            if tp["match"](f):
                return {"slug": tp["slug"], "name": tp["name"], "size": tp["size"], "anchor": tp["anchor"]}
        except Exception:
            continue
    return None


def _score_tier_phrase(score: int | None, rank: int, total: int, band66: int = 0, kind: str = "") -> str:
    """One sentence placing this score in the broader archive context.

    band66 is the live count of files scored 66, passed in from the manifest so this
    sentence cannot go stale (it said "96 files tied at 66" when there were 108).
    kind is the file's type: a recording in the lower band is not a "paper-based" report.
    """
    if score is None:
        return ""
    if score >= 72:
        return "That score is the highest in the PURSUE archive - one of eight files tied at the top score of 72 (the Gemini 7 Borman audio, the Gordon Cooper interview, and the Apollo 14, 16, and 17 crew debriefings)."
    if score >= 67:
        return f"That places it just above the archive's densest scoring band - the {band66} files tied at 66 - among the small group of top-scoring files."
    if score >= 66:
        return f"That places it in the archive's densest scoring band - {band66} files tied at 66, anchored by AARO-submitted and Release-02/04 military infrared captures."
    if score >= 65:
        return "That places it one rubric point below the 66-point military-capture band and seven below the archive's top score of 72 - the second tier in the archive."
    if score >= 60:
        return f"That places it in the mid-archive band ({rank} of {total} by score). The score reflects the rubric's read on evidentiary weight, not the underlying event's significance."
    if kind == "video":
        return f"That places it in the lower-scoring band of the archive ({rank} of {total} by score), typical of recordings that are not instrumented military sensor captures."
    return f"That places it in the lower-scoring band of the archive ({rank} of {total} by score), typical of investigative-record style files where the report is paper-based rather than instrumented."


def _rank_map(all_files: list[dict]) -> dict[str, int]:
    """File id -> rank (1-indexed) by score desc, ties broken by id."""
    ranked = sorted(all_files, key=lambda g: (-((g.get("score") or {}).get("value") or 0), g.get("id", "")))
    return {g["id"]: i + 1 for i, g in enumerate(ranked)}


def _agency_rank_map(all_files: list[dict]) -> dict[str, tuple[int, int]]:
    """File id -> (rank within agency, total files in agency)."""
    from collections import defaultdict
    by_agency: dict[str, list[dict]] = defaultdict(list)
    for f in all_files:
        by_agency[f.get("agency", "")].append(f)
    result: dict[str, tuple[int, int]] = {}
    for agency, files in by_agency.items():
        files.sort(key=lambda g: (-((g.get("score") or {}).get("value") or 0), g.get("id", "")))
        for i, g in enumerate(files):
            result[g["id"]] = (i + 1, len(files))
    return result


def _category_page(f: dict) -> dict | None:
    """Map a file to its category hub page (slug + display name) using the
    same match logic as build_categories, so the breadcrumb can deep-link
    each file page to its category landing page. Returns None if no hub
    page matches (shouldn't happen for current manifest, but stay safe)."""
    for cat in CATEGORIES:
        try:
            if cat["match"](f):
                return {"slug": cat["slug"], "name": cat["h1"]}
        except Exception:
            continue
    return None


def _human_size(n: int | None) -> str:
    if not n:
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}" if isinstance(n, float) else f"{n} {unit}"
        n = n / 1024
    return f"{n:.1f} TB"


def _build_env() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True, lstrip_blocks=True,
    )


_SERIES_RE = re.compile(r"^(.+?)[-_]section[-_]?(\d+)$", re.IGNORECASE)


def _series_neighbors(f: dict, all_files: list[dict]) -> tuple[dict | None, dict | None]:
    """If this file is part of a paginated series (e.g. FBI 62-HQ-83894-section-N),
    return (prev, next) file dicts for rel=prev/next link tags. Else (None, None)."""
    m = _SERIES_RE.match(f.get("id", ""))
    if not m:
        return None, None
    base, num_str = m.group(1), m.group(2)
    try:
        num = int(num_str)
    except ValueError:
        return None, None
    by_section = {}
    for g in all_files:
        gm = _SERIES_RE.match(g.get("id", ""))
        if gm and gm.group(1) == base:
            try:
                by_section[int(gm.group(2))] = g
            except ValueError:
                continue
    prev_f = by_section.get(num - 1) if (num - 1) in by_section else None
    next_f = by_section.get(num + 1) if (num + 1) in by_section else None
    return prev_f, next_f


def _related_files(f: dict, all_files: list[dict], limit: int = 6) -> list[dict]:
    """Pick files in the same category as f, ranked by score desc, excluding self.
    Falls back to same agency if category is too small."""
    cat = f.get("category")
    agency = f.get("agency")
    fid = f.get("id")
    same_cat = [g for g in all_files if g.get("category") == cat and g.get("id") != fid]
    if len(same_cat) < limit:
        same_agency = [g for g in all_files
                       if g.get("agency") == agency
                       and g.get("id") != fid
                       and g.get("id") not in {x["id"] for x in same_cat}]
        same_cat += same_agency
    same_cat.sort(key=lambda g: (g.get("score") or {}).get("value") or 0, reverse=True)
    return [
        {
            "id": g["id"],
            "title": g.get("title") or g["id"],
            "agency": g.get("agency"),
            "type": g.get("type"),
            "score": g.get("score"),
        }
        for g in same_cat[:limit]
    ]


_YEAR_RE = re.compile(r'\b(19|20)\d{2}\b')


def _event_year(f: dict) -> str:
    """Extract the encounter year for SEO keywords. Order:
    1. 4-digit year in title (e.g. '..., 1965' or 'October 2023')
    2. 4-digit year in id slug
    3. date_event if it parses as YYYY-MM-DD
    4. Empty string
    """
    for s in (f.get("title", ""), f.get("id", "")):
        m = _YEAR_RE.search(s or "")
        if m:
            return m.group(0)
    de = f.get("date_event") or ""
    if len(de) >= 4 and de[:4].isdigit():
        return de[:4]
    return ""


def _seo_titles_map(all_files: list[dict]) -> dict[str, str]:
    """Build {file_id: differentiated_title} for SEO uniqueness.

    When multiple files share the same CSV Title (multi-row PDFs where the
    same underlying file gets multiple CSV row representations), all share
    the same title text. That creates duplicate <title> tags across multiple
    URLs, which is a real SEO problem (Google treats duplicate-title pages
    as competing for the same ranking).

    Fix: group files by title; within each duplicate group, append
    "(record N)" where N is the order of appearance in the manifest (1-indexed).
    When a title is unique, leave it alone. This avoids the trap of trying
    to extract a "record number" from the slug (which would mis-extract years
    like 2023, 2024 from slugs that don't actually have a record suffix).
    """
    from collections import defaultdict
    title_groups: dict[str, list[str]] = defaultdict(list)
    for f in all_files:
        title_groups[f.get("title", "")].append(f["id"])

    seo = {}
    for title, ids in title_groups.items():
        if len(ids) <= 1:
            seo[ids[0]] = title
            continue
        # Multi-file group: number by manifest order of appearance
        for n, fid in enumerate(ids, start=1):
            seo[fid] = f"{title} (record {n})"
    return seo


# Document text on PDF file pages. Search Console (2026-10-13) showed Google indexing
# only 224 of ~520 sitemap URLs: 127 file pages crawled and rejected, 204 URLs never
# crawled. A file page's own content was war.gov's description (published identically by
# war.gov and every other tracker) plus rubric text shared with every other page, while
# the document's own words, already extracted for search, never appeared. This puts a
# clean excerpt of them on the page.
_EXCERPT_WORDS = 1000
# The day document text was added to file pages. A page that gained it is a substantively
# changed page, so its sitemap lastmod and JSON-LD dateModified move to this date.
DOC_TEXT_ADDED = "2026-10-13"
# Pages whose main content changed after their release date (war.gov edited the row).
PAGE_MODIFIED = {
    "dow-uap-d042-range-fouler-debrief-japan-2023": "2026-10-23",  # retitled, new file
    "fbi-uap-d043-fd-302-unidentified-aerial-object-observation-report-2026": "2026-10-26",  # description
}
_WORDISH = re.compile(r"[(\"'\[]*[A-Za-z][A-Za-z'\-]{1,20}[.,;:)\"'\]!?]*")
_VOWEL = re.compile(r"[aeiouyAEIOUY]")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clean_line(line: str) -> str | None:
    """Keep a line only if it reads as words (OCR noise from scans is mostly symbol soup)."""
    toks = _CTRL.sub(" ", line).split()
    if len(toks) < 2:
        return None
    good = sum(1 for t in toks if _WORDISH.fullmatch(t) and _VOWEL.search(t))
    return " ".join(toks) if good / len(toks) >= 0.6 else None


_excerpt_cache: dict[str, dict | None] = {}


def _doc_excerpt(f: dict) -> dict | None:
    """Memoized per file id: the file page and the sitemap both need it."""
    if f["id"] not in _excerpt_cache:
        _excerpt_cache[f["id"]] = _build_doc_excerpt(f)
    return _excerpt_cache[f["id"]]


def _page_modified(f: dict) -> str:
    """A file page's dateModified: its release date, or DOC_TEXT_ADDED if it carries document
    text and was released before that."""
    released = f.get("date_released") or ""
    if f["id"] in PAGE_MODIFIED:
        return PAGE_MODIFIED[f["id"]]
    if released and released < DOC_TEXT_ADDED and _doc_excerpt(f):
        return DOC_TEXT_ADDED
    return released


def _release_links() -> dict[str, dict]:
    """Release date -> that release's drop page, so a file page can link to its release."""
    p = ROOT / "data" / "drops.json"
    if not p.exists():
        return {}
    drops = json.loads(p.read_text(encoding="utf-8")).get("drops", [])
    return {d["date"]: {"url": f"/drops/{d['date']}-drop-{d['number']:02d}", "num": f"{d['number']:02d}"}
            for d in drops}


def _build_doc_excerpt(f: dict) -> dict | None:
    """Up to _EXCERPT_WORDS words of the cleanest pages of a PDF's extracted text, in order."""
    if f.get("type") != "pdf":
        return None
    tp = (f.get("extracted") or {}).get("text_path")
    if not tp or not (ROOT / tp).exists():
        return None
    raw = (ROOT / tp).read_text(encoding="utf-8", errors="replace")
    parts = re.split(r"=== PAGE (\d+) ===", raw)
    pages = ([(int(parts[i]), parts[i + 1]) for i in range(1, len(parts) - 1, 2)]
             if len(parts) > 1 else [(None, raw)])
    out, shown = [], 0
    for n, text in pages:
        lines = [c for c in (_clean_line(ln) for ln in text.splitlines()) if c]
        if sum(len(ln.split()) for ln in lines) < 25:
            continue
        kept = []
        for ln in lines:
            w = len(ln.split())
            if shown + w > _EXCERPT_WORDS:
                break
            kept.append(ln)
            shown += w
        if kept:
            out.append({"n": n, "text": "\n".join(kept)})
        if shown >= _EXCERPT_WORDS - 20:
            break
    if shown < 80:
        return None
    nums = [p["n"] for p in out if p["n"] is not None]
    return {"pages": out, "words_shown": shown, "total_pages": len(pages),
            "page_list": ", ".join(str(n) for n in nums)}


def _transcript_text(f: dict) -> str | None:
    """Read the plain-text transcript at BUILD time so it can be embedded
    server-side in the file page HTML. The old template fetched the .vtt
    client-side from extracted/transcripts/, but that directory is gitignored
    and never deployed - so the fetch 404'd and the transcript never showed.
    Embedding the text at build time both fixes that and surfaces substantial
    unique content (e.g. the 90k-char Apollo 14 debriefing) to crawlers.
    Returns None for the silent sensor videos that have no linked transcript."""
    tp = (f.get("extracted") or {}).get("transcript_path")
    if not tp:
        return None
    txt = ROOT / Path(tp).with_suffix(".txt")
    if txt.exists():
        body = txt.read_text(encoding="utf-8", errors="replace").strip()
        if len(body) >= 20:
            return body
    # Fallback: strip WEBVTT header + timestamps out of the .vtt.
    vtt = ROOT / tp
    if vtt.exists():
        lines = [
            ln for ln in vtt.read_text(encoding="utf-8", errors="replace").splitlines()
            if ln.strip() and "-->" not in ln and ln.strip() != "WEBVTT"
            and not ln.strip().isdigit()
        ]
        body = " ".join(lines).strip()
        if len(body) >= 20:
            return body
    return None


def _render_file_pages(env: Environment, manifest: dict) -> None:
    tpl = env.get_template("file.html.j2")
    release_links = _release_links()
    all_files = manifest["files"]
    seo_titles = _seo_titles_map(all_files)
    rank_by_id = _rank_map(all_files)
    agency_rank_by_id = _agency_rank_map(all_files)
    total_files = len(all_files)
    band66 = sum(1 for g in all_files if (g.get("score") or {}).get("value") == 66)
    for f in all_files:
        out = GEN_FILES / f"{f['id']}.html"
        size_h = _human_size(f.get("size_bytes"))
        prev_f, next_f = _series_neighbors(f, all_files)
        # Build per-file score-component explanations from the rubric choices
        comps = (f.get("score") or {}).get("detail") or {}
        score_explanations = {}
        is_reference = _is_reference_record(f)
        for cname, c in comps.items():
            choice = c.get("choice") if isinstance(c, dict) else None
            if is_reference and cname in REFERENCE_EXPLANATIONS:
                score_explanations[cname] = REFERENCE_EXPLANATIONS[cname](f)
            elif choice and cname in CHOICE_EXPLANATIONS and choice in CHOICE_EXPLANATIONS[cname]:
                score_explanations[cname] = CHOICE_EXPLANATIONS[cname][choice](f)
        rank = rank_by_id.get(f["id"])
        ag_rank, ag_total = agency_rank_by_id.get(f["id"], (None, None))
        score_val = (f.get("score") or {}).get("value")
        archive_context = {
            "rank": rank,
            "total": total_files,
            "agency_rank": ag_rank,
            "agency_total": ag_total,
            "tier_phrase": _score_tier_phrase(score_val, rank or 999, total_files, band66, f.get("type") or ""),
            "topic_page": _topic_page_for(f),
        }
        ctx = {
            "f": f,
            "seo_title": seo_titles[f["id"]],
            "subscribe_html": _subscribe_block,
            "size_human": size_h,
            "event_year": _event_year(f),
            "site_name": SITE_NAME,
            "site_url": SITE_URL,
            "og_card": f"../og-cards/{f['id']}.png",
            "amazon_tag": AMAZON_AFFILIATE_TAG,
            "buy_me_coffee": BUY_ME_COFFEE_USERNAME,
            "patreon_user": PATREON_USERNAME,
            "enable_ads": ENABLE_ADS,
            "adsense_client_id": ADSENSE_CLIENT_ID,
            "related_files": _related_files(f, all_files),
            "category_page": _category_page(f),
            "series_prev": prev_f,
            "series_next": next_f,
            "archive_context": archive_context,
            "score_explanations": score_explanations,
            "is_reference": is_reference,
            "agency_label": _agency_display(f),
            "transcript_text": _transcript_text(f),
            "doc_excerpt": _doc_excerpt(f),
            "page_modified": _page_modified(f),
            "release_link": release_links.get(f.get("date_released")),
        }
        out.write_text(tpl.render(**ctx), encoding="utf-8")


def _build_timeline(manifest: dict) -> None:
    items = []
    for f in manifest["files"]:
        items.append({
            "id": f["id"],
            "title": f.get("title"),
            "date": f.get("date_event") or f.get("date_released"),
            "category": f.get("category"),
            "agency": f.get("agency"),
            "score": (f.get("score") or {}).get("value"),
            "url": f"/files/{f['id']}",
        })
    items.sort(key=lambda x: x["date"] or "")
    GEN_TIMELINE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def _build_map(manifest: dict) -> None:
    pts = []
    for f in manifest["files"]:
        g = f.get("geo") or {}
        if g.get("lat") is not None and g.get("lng") is not None:
            pts.append({
                "id": f["id"],
                "title": f.get("title"),
                "lat": g["lat"], "lng": g["lng"],
                "place": g.get("place"),
                "score": (f.get("score") or {}).get("value"),
                "url": f"/files/{f['id']}",
            })
    GEN_MAP.write_text(json.dumps(pts, ensure_ascii=False, indent=2), encoding="utf-8")


def _build_feed(manifest: dict) -> None:
    try:
        from feedgen.feed import FeedGenerator
    except ImportError:
        print("  feedgen missing - skipping RSS")
        return
    fg = FeedGenerator()
    fg.id(SITE_URL + "/")
    fg.title(SITE_NAME)
    fg.link(href=SITE_URL, rel="alternate")
    fg.description(SITE_DESCRIPTION)
    fg.language("en")
    for f in sorted(manifest["files"], key=lambda x: x.get("date_released") or "", reverse=True)[:50]:
        fe = fg.add_entry()
        fe.id(f"{SITE_URL}/files/{f['id']}")
        fe.title(f.get("title") or f["id"])
        fe.link(href=f"{SITE_URL}/files/{f['id']}")
        fe.description(f.get("summary") or f.get("title") or "")
        d = f.get("date_released") or "2026-05-08"
        try:
            dt = datetime.fromisoformat(d).replace(tzinfo=timezone.utc)
        except Exception:
            dt = datetime.now(timezone.utc)
        fe.published(dt)
    fg.rss_file(str(GEN_FEED), pretty=True)
    # Inject the XSL stylesheet PI so browsers render the feed as a friendly
    # subscribe page. RSS readers ignore the PI and parse the XML normally.
    feed_text = GEN_FEED.read_text(encoding="utf-8")
    if "<?xml-stylesheet" not in feed_text:
        feed_text = feed_text.replace(
            "<?xml version='1.0' encoding='UTF-8'?>",
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<?xml-stylesheet type="text/xsl" href="/generated/feed.xsl"?>',
            1,
        )
        # feedgen sometimes uses double quotes already
        feed_text = feed_text.replace(
            '<?xml version="1.0" encoding="UTF-8"?>\n<?xml-stylesheet'
            ' type="text/xsl" href="/generated/feed.xsl"?>'
            '\n<?xml-stylesheet type="text/xsl" href="/generated/feed.xsl"?>',
            '<?xml version="1.0" encoding="UTF-8"?>\n<?xml-stylesheet type="text/xsl" href="/generated/feed.xsl"?>',
        )
        GEN_FEED.write_text(feed_text, encoding="utf-8")


def _build_video_sitemap(manifest: dict) -> None:
    """Google Video Search ingests video sitemaps separately. Each <video>
    block needs: thumbnail, title, description, content_loc OR player_loc,
    duration optional. Files are submitted alongside the main sitemap.
    """
    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
             'xmlns:video="http://www.google.com/schemas/sitemap-video/1.1">']
    n = 0
    for f in manifest["files"]:
        if f.get("type") != "video":
            continue
        fid = f["id"]
        page = f"{SITE_URL}/files/{html.escape(fid)}"
        thumb = f"{SITE_URL}/generated/og-cards/{html.escape(fid)}.png"
        title = html.escape((f.get("title") or fid)[:100])
        # Video description must be 5-2048 chars
        desc = (f.get("summary") or f.get("title") or fid)
        desc = html.escape(desc[:2000])
        if len(desc) < 5:
            desc = title
        # content_loc mirrors the page player's serve order (mirror-first): the
        # R2 mirror is the URL we control and the one Googlebot can always fetch.
        # player_loc is deliberately NOT emitted: it must be an embeddable player,
        # not the watch page itself (which <loc> already is) - a page-URL
        # player_loc muddies Google's watch-page determination.
        content_loc = f.get("mirror_url") or f.get("video_url") or f.get("source_url") or ""
        pub_date = (f.get("date_released") or "2026-05-08") + "T00:00:00Z"
        parts.append(f"<url><loc>{page}</loc>")
        parts.append("<video:video>")
        parts.append(f"<video:thumbnail_loc>{thumb}</video:thumbnail_loc>")
        parts.append(f"<video:title>{title}</video:title>")
        parts.append(f"<video:description>{desc}</video:description>")
        if content_loc:
            parts.append(f"<video:content_loc>{html.escape(content_loc)}</video:content_loc>")
        dur = f.get("duration")
        if isinstance(dur, int) and 0 < dur <= 28800:
            parts.append(f"<video:duration>{dur}</video:duration>")
        parts.append(f"<video:publication_date>{pub_date}</video:publication_date>")
        parts.append(f"<video:family_friendly>yes</video:family_friendly>")
        parts.append(f"<video:requires_subscription>no</video:requires_subscription>")
        parts.append("</video:video>")
        parts.append("</url>")
        n += 1
    parts.append("</urlset>")
    (ROOT / "video-sitemap.xml").write_text("\n".join(parts), encoding="utf-8")
    print(f"  video sitemap: {n} video entries")


def _source_lastmod(url_path: str, dirty: set[str], today: str) -> str:
    """When a page's source file last really changed: today if it has uncommitted edits,
    else its last commit date. Google uses lastmod only "if it's consistently and verifiably
    accurate" (Search Central, build-sitemap), and these pages used to report the build date."""
    slug = url_path.strip("/")
    if not slug:
        candidates = ["index.html"]
    else:
        candidates = [f"generated/{slug}.html", f"generated/categories/{slug}.html",
                      f"generated/{slug}/index.html"]
    for rel in candidates:
        if not (ROOT / rel).exists():
            continue
        if rel in dirty:
            return today
        out = subprocess.run(["git", "log", "-1", "--format=%cs", "--", rel], cwd=ROOT,
                             capture_output=True, text=True).stdout.strip()
        return out or today
    return today


def _build_sitemap_index() -> None:
    """Sitemap index lets us submit one URL that points to both sitemaps."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
             f"<sitemap><loc>{SITE_URL}/sitemap.xml</loc><lastmod>{today}</lastmod></sitemap>",
             f"<sitemap><loc>{SITE_URL}/video-sitemap.xml</loc><lastmod>{today}</lastmod></sitemap>",
             "</sitemapindex>"]
    (ROOT / "sitemap-index.xml").write_text("\n".join(parts), encoding="utf-8")


def _build_sitemap(manifest: dict) -> None:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout
    dirty = {line[3:].strip().strip('"') for line in status.splitlines()}
    # Homepage
    parts.append(f"<url><loc>{SITE_URL}/</loc><lastmod>{_source_lastmod('/', dirty, today)}</lastmod>"
                 f"<priority>1.0</priority><changefreq>daily</changefreq></url>")
    # High-value editorial pages - lastmod = when the page's source last changed.
    # ALL URLs are extension-less canonical forms that serve 200 direct
    # (no redirect chains). The /pretty alias and /generated/X both serve
    # the same content; we choose the pretty form in the sitemap.
    for path, prio, freq in [
        ("/verdict", "0.95", "weekly"),
        ("/top-10", "0.95", "weekly"),
        ("/press", "0.85", "monthly"),
        ("/drops", "0.9", "weekly"),
        ("/revisions", "0.9", "weekly"),
        ("/changes", "0.9", "weekly"),
        ("/about", "0.7", "monthly"),
        ("/contact", "0.6", "monthly"),
        ("/privacy", "0.5", "monthly"),
        ("/faq", "0.85", "monthly"),
        ("/glossary", "0.85", "monthly"),
        ("/methodology", "0.9", "monthly"),
        ("/verify", "0.9", "monthly"),
        ("/rubric", "0.9", "monthly"),
        ("/search", "0.85", "weekly"),
        ("/timeline", "0.85", "weekly"),
        ("/borman-incident", "0.9", "monthly"),
        ("/apollo-12-ufo-photos", "0.9", "monthly"),
        ("/fbi-62-hq-83894", "0.9", "monthly"),
        ("/aaro-unresolved-uap", "0.9", "monthly"),
        ("/pursue-program", "0.9", "monthly"),
        ("/apollo-17-ufo-records", "0.9", "monthly"),
        ("/diplomatic-uap-cables", "0.9", "monthly"),
        ("/cia-ufo-files-explained", "0.9", "monthly"),
        ("/fbi-modern-uap-files", "0.9", "monthly"),
        ("/robertson-panel", "0.9", "monthly"),
        ("/project-blue-book-special-report-14", "0.9", "monthly"),
        ("/gordon-cooper-ufo", "0.9", "monthly"),
        ("/u-2-ufo-sightings", "0.9", "monthly"),
        ("/apollo-16-ufo", "0.9", "monthly"),
        ("/gemini-4-ufo", "0.9", "monthly"),
        ("/mercury-fireflies", "0.9", "monthly"),
        ("/apollo-11-ufo", "0.9", "monthly"),
        ("/cia-harare-ufo-2008", "0.9", "monthly"),
        ("/cia-himalayan-ufo-1968", "0.9", "monthly"),
        ("/fbi-2023-uap-investigation", "0.9", "monthly"),
        ("/cia-sary-shagan-laser-uap-1973", "0.9", "monthly"),
        ("/skylab-three-crews-light-observations", "0.9", "monthly"),
        ("/gemini-5-snow-debris", "0.9", "monthly"),
        ("/apollo-12-medical-debrief-coronal-discharges", "0.9", "monthly"),
        ("/uap-data-csv", "0.9", "weekly"),
        ("/deep-dives", "0.9", "weekly"),
        ("/australia-1971-blue-book-review", "0.9", "monthly"),
        ("/cia-budapest-saucer-letter-1955", "0.9", "monthly"),
        ("/odni-uap-d001-helicopter-encounter", "0.9", "monthly"),
        ("/pursue-release-02-pentagon-videos", "0.9", "monthly"),
        ("/doe-nuclear-uap-files", "0.9", "monthly"),
        ("/cia-uap-d001-1973-ussr", "0.9", "monthly"),
        ("/western-us-uap-event-2023", "0.9", "monthly"),
        ("/cheyenne-mountain-uap-backscattering-explanation", "0.9", "monthly"),
        ("/dow-uap-pr116-explained", "0.9", "monthly"),
        ("/astronaut-light-flashes-explained", "0.9", "monthly"),
        ("/sts-80-unidentified-object-explained", "0.9", "monthly"),
        ("/1998-white-house-ufo-correspondence", "0.9", "monthly"),
        ("/api", "0.8", "monthly"),
        ("/fbi-ufo-files/", "0.9", "weekly"),
        ("/aawsap-files/", "0.9", "weekly"),
        ("/military-uap-files/", "0.9", "weekly"),
        ("/nasa-ufo-photos/", "0.9", "weekly"),
        ("/state-department-uap-cables/", "0.9", "weekly"),
        ("/cia-ufo-files/", "0.9", "weekly"),
        ("/intel-and-doe-uap-files/", "0.9", "weekly"),
        ("/videos/", "0.9", "weekly"),
    ]:
        parts.append(f"<url><loc>{SITE_URL}{path}</loc><lastmod>{_source_lastmod(path, dirty, today)}</lastmod>"
                     f"<priority>{prio}</priority><changefreq>{freq}</changefreq></url>")
    # Drop detail pages - lastmod = when the page's source last changed. Extension-less canonical.
    drop_dir = ROOT / "generated" / "drops"
    if drop_dir.exists():
        for drop_html in sorted(drop_dir.glob("*.html")):
            if drop_html.name == "index.html":
                continue
            stem = drop_html.stem  # filename without .html
            lastmod = _source_lastmod(f"drops/{stem}", dirty, today)
            parts.append(
                f"<url><loc>{SITE_URL}/drops/{html.escape(stem)}</loc>"
                f"<lastmod>{lastmod}</lastmod>"
                f"<priority>0.85</priority><changefreq>monthly</changefreq></url>"
            )
    # File detail pages - lastmod = date_released, or the day document text was added
    # (see _page_modified); today if the release date is missing
    for f in manifest["files"]:
        lastmod = _page_modified(f) or today
        parts.append(
            f"<url><loc>{SITE_URL}/files/{html.escape(f['id'])}</loc>"
            f"<lastmod>{lastmod}</lastmod>"
            f"<priority>0.8</priority><changefreq>monthly</changefreq></url>"
        )
    parts.append("</urlset>")
    (ROOT / "sitemap.xml").write_text("\n".join(parts), encoding="utf-8")


def run() -> None:
    ensure_dirs()
    if not MANIFEST_PATH.exists():
        print("  (no manifest)")
        return
    if not (TEMPLATES_DIR / "file.html.j2").exists():
        print("  (no file template; expected templates/file.html.j2)")
        return
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    env = _build_env()
    _render_file_pages(env, manifest)
    _build_timeline(manifest)
    _build_map(manifest)
    _build_feed(manifest)
    _build_sitemap(manifest)
    _build_video_sitemap(manifest)
    _build_sitemap_index()
    print(f"  built site: {len(manifest['files'])} pages + RSS + sitemap + timeline + map")


if __name__ == "__main__":
    run()
