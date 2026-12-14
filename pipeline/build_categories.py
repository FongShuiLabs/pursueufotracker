"""Stage 9.7: SEO category landing pages.

Builds one page per topical cluster: fbi-ufo-files, military-uap-files,
nasa-ufo-photos, state-department-uap-cables. Each targets a distinct search
query, contains 50-100+ internal links to file pages, structured data
(CollectionPage + ItemList + BreadcrumbList), and a unique editorial intro
so they're not duplicate content.

Output: generated/categories/<slug>.html
URL:    /<slug>/  (via _redirects rewrite)
"""
from __future__ import annotations
import html as _html
import json
from pathlib import Path

from .config import MANIFEST_PATH, ROOT, GENERATED_DIR, SITE_NAME, SITE_URL, ensure_dirs


_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen "
         "fourteen fifteen sixteen seventeen eighteen nineteen").split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
_MONTHS = ("January February March April May June July August September October "
           "November December").split()


def _num_words(n: int) -> str:
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("-" + _ONES[n % 10] if n % 10 else "")
    if n < 1000:
        return _ONES[n // 100] + " hundred" + (" " + _num_words(n % 100) if n % 100 else "")
    return str(n)


def _month_span(files: list[dict]) -> str:
    """'May-August 2026' from the release dates of the files a hub actually holds."""
    ds = sorted(f["date_released"] for f in files if f.get("date_released"))
    if not ds:
        return ""
    (y0, m0), (y1, m1) = (tuple(int(p) for p in ds[0].split("-")[:2]),
                          tuple(int(p) for p in ds[-1].split("-")[:2]))
    if (y0, m0) == (y1, m1):
        return f"{_MONTHS[m0 - 1]} {y0}"
    if y0 == y1:
        return f"{_MONTHS[m0 - 1]}-{_MONTHS[m1 - 1]} {y0}"
    return f"{_MONTHS[m0 - 1]} {y0}-{_MONTHS[m1 - 1]} {y1}"


def _resolve(cat: dict, files: list[dict]) -> dict:
    """Fill the @@TOKENS@@ in a hub's text from its live file list.

    Why: the hubs hard-coded their own totals ("FBI UFO Files: 87 Bureau
    Records", "Pentagon UAP Files: 171 ...") in <title>, meta description and
    intro. Those went stale with every drop (FBI is 104, DoD 190 -> 257) and no
    guard looked at them, so the most search-facing text on each hub was wrong.
    Deriving the totals here means they cannot drift again."""
    n = len(files)
    words = _num_words(n)
    tokens = {"@@N@@": str(n), "@@NWORD@@": words[:1].upper() + words[1:],
              "@@nword@@": words, "@@SPAN@@": _month_span(files)}
    out = dict(cat)
    for key in ("title", "h1", "intro", "meta_desc"):
        v = out.get(key)
        if isinstance(v, str):
            for tok, val in tokens.items():
                v = v.replace(tok, val)
            assert "@@" not in v, f"unresolved token in hub {cat['slug']!r} {key}: {v[:90]!r}"
            out[key] = v
    return out


def _subscribe_block() -> str:
    """Sitewide subscribe component (see pipeline/subscribe.py). Imported lazily
    because build_site imports this module at import time."""
    from .subscribe import subscribe_html
    return subscribe_html("page")


def is_aawsap(f: dict) -> bool:
    """AAWSAP hub membership. The Release 06 records carry "aawsap" in their id; the nine
    Release 07 BAASS records do not, but war.gov's description of every AAWSAP record names
    the program in full (verified 2026-10-26: this matches exactly the 53 rows war.gov tags
    TAG:AAWSAP in the CSV's PDF Pairing column). preflight check-counts uses the same rule."""
    return ("aawsap" in (f.get("id") or "")
            or "Advanced Aerospace Weapon System Applications Program" in (f.get("summary") or ""))


CATEGORIES = [
    {
        "slug": "fbi-ufo-files",
        "title": "FBI UFO Files: @@N@@ Bureau Records Trump Declassified",
        "h1": "FBI UFO Files",
        "match": lambda f: f.get("category") == "fbi" or f.get("agency") == "FBI",
        "intro": (
            "@@NWORD@@ FBI files have been declassified across the Trump PURSUE releases (@@SPAN@@). "
            "The largest single "
            "block is the Bureau's central case file <strong>62-HQ-83894</strong> (18 PDFs), which "
            "aggregates UFO and flying-disc investigations from <strong>June 1947 through July 1968</strong> "
            "- 21 years of running investigative records. The release also includes Oak Ridge, "
            "Tennessee incident reporting, eyewitness testimonies and public reports from the period, "
            "technical proposals on propulsion systems engineers thought might explain the reported "
            "objects, and case file pages newly declassified beyond what the FBI Vault has previously "
            "posted. <strong>Release 03 (June 2026) added 29 more FBI records</strong> - modern Unidentified "
            "Anomalous Phenomena reports that extend the Bureau's UFO record from the 1947-1968 vault into "
            "the present, including the 2022 Colorado Springs incident (FD-1057 and a digital rendering), "
            "2026 Northeastern 'orb' sightings (FD-302 reports), and the FBI-UAP-PR003 'Orbs Over the Pond' "
            "video - walked through in <a href='/fbi-modern-uap-files'>our FBI modern UAP files deep dive</a>. "
            "<strong>Release 05 (August 2026) added 17 more</strong> - eight FD-302 interview reports, eight "
            "digital renderings the FBI prepared in 2026 as visual aids from witnesses' descriptions, and "
            "FBI-UAP-PR007, thermal-imaging video captured by a U.S. Government Special Agent. "
            "Most files are partially redacted; we mark redaction status on each. All are public "
            "domain U.S. Government works under 17 U.S.C. § 105. For a file-by-file walkthrough of the "
            "62-HQ-83894 cluster, see <a href='/fbi-62-hq-83894'>our dedicated deep dive</a>."
        ),
        "meta_desc": (
            "All @@N@@ FBI UFO files declassified across the Trump administration's 2026 PURSUE releases. "
            "Central case file 62-HQ-83894, Oak Ridge incidents, 1947-1968 investigations, plus 2022 "
            "Colorado Springs and 2026 Northeastern orb reports. Indexed, searchable, full SHA-256 verification."
        ),
        "keywords": "FBI UFO files, FBI UFO declassified, 62-HQ-83894, FBI flying disc investigation, Oak Ridge UFO, FBI vault UFO, Trump FBI UFO release, PURSUE FBI",
    },
    # Before military-uap-files: the file-page breadcrumb takes the FIRST matching hub,
    # so the AAWSAP records link to this hub rather than the general Pentagon one.
    {
        "slug": "aawsap-files",
        "title": "AAWSAP Files & DIRDs: @@N@@ Released DIA Program Records",
        "h1": "AAWSAP Records and DIRDs",
        "match": is_aawsap,
        "intro": (
            "@@NWORD@@ records of the <strong>Advanced Aerospace Weapon System Applications Program "
            "(AAWSAP)</strong>, a Defense Intelligence Agency program that war.gov describes as active from "
            "2008 to 2012, have been released in PURSUE: 44 in Release 06 (September 2026) and nine in "
            "Release 07 (October 2026). They fall into three groups. "
            "The first is the program's administrative file: a "
            "<a href='/files/dow-uap-d110-aawsap-statement-of-objectives-july-2008'>July 2008 statement of "
            "objectives</a> that frames AAWSAP as a contractor-supported effort to assess far-term foreign "
            "aerospace threats out to the year 2050 across 12 technical study areas, a September 2008 "
            "solicitation and original order, and five contract modifications from 2009 and 2010. The second "
            "is the program's <strong>Defense Intelligence Reference Documents (DIRDs)</strong>: technical "
            "papers on subjects from metallic glasses and biomaterials to warp drives, traversable wormholes "
            "and negative-mass propulsion. War.gov describes DIRDs as reference and synthesis products rather "
            "than original research, notes that not every paper directly concerns aerospace systems or threat "
            "assessment, and cautions that its summaries should not be read as implying current validation of "
            "the concepts discussed. Its descriptions say 38 DIRDs were produced between 2009 and 2011; PURSUE "
            "has released 37. The third group, added in Release 07, is nine records involving Bigelow Aerospace "
            "Advanced Space Studies (BAASS): MUFON reports prepared for BAASS (November 2008), a December 2008 "
            "data-warehouse proposal called Project Capella, the BAASS project management plan, four BAASS "
            "monthly reports from 2009, an April 2010 investigation report on a Utah ranch, and a November 2010 "
            "BAASS self-assessment of its UAP analysis capabilities. None of the Release 06 records reports a "
            "sighting. At least one Release 07 record does describe reported events: the Utah ranch report "
            "records residents' accounts of orbs of light and other phenomena. Every record here carries the "
            "rubric's default Anomalousness Index for a document, so the score is not a finding about any "
            "event a record describes. All are flagged as redacted."
        ),
        "meta_desc": (
            "All @@N@@ AAWSAP records in the Trump PURSUE disclosure: the Defense Intelligence Agency program's "
            "2008 statement of objectives, solicitation and contract modifications, its Defense Intelligence "
            "Reference Documents (DIRDs) on topics from metallic glasses to warp drives, and BAASS reports and "
            "plans. Mirrored and SHA-256 verified."
        ),
        "keywords": "AAWSAP, AAWSAP files, AAWSAP DIRD, DIRD list, Defense Intelligence Reference Documents, DIA AAWSAP, Advanced Aerospace Weapon System Applications Program, AAWSAP statement of objectives, PURSUE AAWSAP, war.gov AAWSAP",
    },
    {
        "slug": "military-uap-files",
        "title": "Pentagon UAP Files: @@N@@ Department of War Records From the Trump UFO Release",
        "h1": "Pentagon UAP & Military Encounter Files",
        "match": lambda f: f.get("agency") == "DoD",
        "intro": (
            "@@NWORD@@ Department of War files cover U.S. military Unidentified Anomalous "
            "Phenomena encounters and historical investigations from <strong>the 1940s to the 2020s</strong>. "
            "These include AARO mission packets and "
            "Mission Reports (MISREPs) from the Mediterranean, Greek airspace, the Arabian Gulf, the "
            "Indo-Pacific, Iraq, Syria, the UAE, and Yemen - plus a multi-document AARO case from the "
            "<strong>Western United States</strong> added in Release 03 (June 2026). Release 06 (September "
            "2026) added the 1952 Tremonton, Utah film with its Project Blue Book files, an audio "
            "recording of Captain Edward J. Ruppelt's 1952 presentation, and 44 records from the "
            "Defense Intelligence Agency's AAWSAP program (<a href='/aawsap-files/'>see the AAWSAP hub</a>). "
            "Many include full-motion video from "
            "<strong>infrared (IR), electro-optical (EO), and short-wave infrared (SWIR) sensors</strong>. "
            "Nearly all of the archive's densest scoring band, the files tied at 66 on the Anomalousness "
            "Index, are these military sensor captures: trained operators, instrumented capture, and reports "
            "logged as unresolved. The archive's highest scores belong to NASA astronaut records."
        ),
        "meta_desc": (
            "All @@N@@ Pentagon and Department of War UAP files from the Trump 2026 PURSUE releases. "
            "AARO mission reports, MISREPs, Mediterranean, Greece, UAE, Iraq, Syria, Western US, IR/EO/SWIR "
            "sensor captures, the 1952 Tremonton film, AAWSAP records. SHA-256 verified."
        ),
        "keywords": "Pentagon UAP files, DoD UFO files, AARO mission report, MISREP UAP, Greece UAP 2024, UAE UAP, Mediterranean UFO, military UFO video, war.gov UAP, Trump Pentagon UFO",
    },
    {
        "slug": "nasa-ufo-photos",
        "title": "NASA UFO Photos: Apollo, Gemini, Mercury & Skylab UAP Records",
        "h1": "NASA UFO & UAP Records",
        "match": lambda f: f.get("category") in ("nasa", "apollo") or f.get("agency") == "NASA",
        "intro": (
            "@@NWORD@@ NASA files have been declassified under PURSUE - fifteen in Release 01 "
            "(May 8, 2026), seven in Release 02 (May 22, 2026), eleven in Release 03 "
            "(June 12, 2026), and seven in Release 04 (July 10, 2026). They span the earliest U.S. "
            "crewed spaceflights through the Apollo program: <strong>Mercury-Redstone 4 and Mercury-Atlas "
            "7, 8, and 9 air-to-ground audio</strong> (1961-1963), <strong>Gemini 4, 5, 7, and 9 crew "
            "debriefings and audio</strong> - including the Gemini 7 recording in "
            "which astronaut Frank Borman reports an unidentified object in low Earth orbit - "
            "<strong>Apollo 11, 12, 16, and 17 crew debriefings and transcripts</strong>, <strong>Apollo 12 "
            "and 17 mission photography</strong> with highlighted areas of unidentified phenomena above "
            "the lunar horizon, the <strong>Schmitt-Grimaldi lunar flash</strong> that Apollo 17 LMP "
            "Harrison Schmitt reported north of the crater Grimaldi in December 1972, and a "
            "<strong>Skylab crew debriefing</strong> from 1973. Release 03 (June 2026) added the Gemini 4, "
            "5, 7, and 9 debriefings, the <strong>Apollo 16 scientific debriefing</strong>, an interview "
            "excerpt with astronaut <strong>Gordon Cooper</strong>, and a 1962-63 astronaut scientific "
            "debriefing set. Release 04 (July 2026) added the first <strong>Apollo 14 crew debriefings</strong>, "
            "two <strong>Apollo 17 crew medical debriefings</strong>, and three <strong>STS-80 Space "
            "Shuttle images</strong>. Astronaut-witness corroboration is rare in the UAP record. NASA-UAP-D003A "
            "(Borman / Gemini 7) is tied for the highest score (72) in the entire PURSUE release."
        ),
        "meta_desc": (
            "All @@N@@ NASA UFO files in the Trump 2026 PURSUE releases. Apollo 12, 16, and 17 "
            "records, Gemini 4/5/7/9 crew debriefings, Frank Borman and Gordon Cooper audio, Mercury "
            "program audio (1961-63), Skylab debriefing, Schmitt-Grimaldi lunar flash. Astronaut-witness records."
        ),
        "keywords": "NASA UFO photos, Apollo 12 UAP, Apollo 16 UFO, Apollo 11 UFO, Apollo 17 UFO, Gemini 7 UAP, Gemini 4 UFO, Gemini 9 UAP, Gordon Cooper UFO, Frank Borman UFO, Mercury Atlas UFO, Skylab UFO, Schmitt-Grimaldi lunar flash, astronaut UFO sighting, NASA UAP declassified",
    },
    {
        "slug": "state-department-uap-cables",
        "title": "State Department UAP Cables: @@N@@ Diplomatic Records 1952-2004",
        "h1": "State Department UAP Diplomatic Cables",
        "match": lambda f: f.get("category") == "state" or f.get("agency") == "STATE",
        "intro": (
            "@@NWORD@@ U.S. Department of State files were declassified under PURSUE, spanning "
            "<strong>1952 through 2004</strong>. The set includes 5 numbered embassy cables - the "
            "<strong>1985 Papua New Guinea cable</strong> from the U.S. Embassy in Port Moresby to "
            "USCINCPAC, the <strong>1994 cable from Dushanbe documenting a Tajik pilot and three U.S. "
            "citizens encountering an UAP at 41,000 feet over Kazakhstan in a 747</strong>, plus cables "
            "from Tbilisi (Georgia), Mexico, and Ashgabat (Turkmenistan) - and 2 earlier internal State "
            "memoranda from 1952 and 1963 (the 1963 memo from the Executive Office's National Aeronautics "
            "and Space Council). Release 05 (August 2026) added two November 1963 cables from the U.S. "
            "Embassy in Rio de Janeiro about a reported incident at Bahia, Brazil. The cluster is the "
            "State Department's running record of what foreign "
            "governments, foreign aviation authorities, and earlier internal policy reviewers communicated "
            "about UAP through official U.S. channels. For a file-by-file walkthrough with diplomatic "
            "context, see <a href='/diplomatic-uap-cables'>our deep dive</a>."
        ),
        "meta_desc": (
            "All @@N@@ State Department UAP files in the Trump PURSUE releases: embassy cables "
            "(Papua New Guinea 1985, Kazakhstan 1994, Georgia 2001, Mexico 2003, Turkmenistan 2004, Brazil 1963) "
            "plus 2 earlier internal State memos from 1952 and 1963. Indexed and searchable."
        ),
        "keywords": "State Department UFO, UAP diplomatic cable, Papua New Guinea UFO 1985, Kazakhstan UAP 1994, USCINCPAC UAP, embassy UFO cable, Mexico UAP Congress, declassified State UFO, diplomatic UAP cable",
    },
    {
        "slug": "cia-ufo-files",
        "title": "CIA UFO Files: @@N@@ Declassified CIA UAP Records From the Trump Disclosure",
        "h1": "CIA UFO & UAP Files",
        "match": lambda f: f.get("agency") == "CIA",
        "intro": (
            "@@NWORD@@ CIA files have been declassified under PURSUE - eighteen historical Central "
            "Intelligence Agency UAP records added in <strong>Release 03 (June 12, 2026)</strong>, plus "
            "<strong>CIA-UAP-D001</strong>, a 1973 CIA Intelligence Information Report relating to USSR "
            "activity, from Release 02. The Release 03 set reaches back to the agency's earliest UFO work: "
            "the <strong>Scientific Advisory Panel on Unidentified Flying Objects</strong>, a study titled "
            "<strong>'The Central Intelligence Agency and Overhead Reconnaissance'</strong>, the "
            "<strong>CASE 17708 / Dr. Leon Davidson</strong> correspondence, a German scientist's article "
            "on 'flying discs,' and multiple mid-century reports of sightings of unconventional aircraft. "
            "Later releases added four more: two 1955 memoranda on unconventional aircraft sightings "
            "(Release 04) and, in Release 05, memoranda and briefing notes on a November 1964 incident "
            "near Puerto Rico. Most are partially redacted; we mark redaction status on each. All are public domain U.S. "
            "Government works under 17 U.S.C. § 105. For a file-by-file walkthrough - the Robertson Panel's "
            "debunking recommendation, the U-2 history, Project Blue Book, and what PURSUE actually adds - "
            "see <a href='/cia-ufo-files-explained'>our CIA UFO files deep dive</a>."
        ),
        "meta_desc": (
            "All @@N@@ CIA UFO files declassified in the Trump administration's 2026 PURSUE releases. The "
            "CIA Scientific Advisory Panel on UFOs, 'The CIA and Overhead Reconnaissance,' the Leon "
            "Davidson / CASE 17708 correspondence, mid-century sighting reports, and the 1973 USSR "
            "intelligence report. Indexed, searchable, SHA-256 verified."
        ),
        "keywords": "CIA UFO files, CIA UAP declassified, CIA Scientific Advisory Panel UFO, CIA overhead reconnaissance UFO, Leon Davidson UFO, CASE 17708, CIA flying disc, CIA-UAP-D001, Trump CIA UFO release, PURSUE CIA",
    },
    {
        "slug": "intel-and-doe-uap-files",
        "title": "Intelligence Community, DOE & Government UAP Files: ODNI, Energy Department, and Federal Records",
        "h1": "Intelligence Community, DOE & Government UAP Records",
        "match": lambda f: f.get("agency") in ("ODNI", "DOE", "ICA", "USG", "EOP", "LLE", "FAA", "NARA"),
        "intro": (
            "@@NWORD@@ UAP files from intelligence-community, Department of Energy, federal-government, "
            "Executive Office of the President, and local law enforcement sources have "
            "been declassified under PURSUE (the CIA's records now have <a href='/cia-ufo-files'>their own "
            "section</a>). The cluster includes "
            "<strong>ODNI-UAP-D001</strong> (the USPER Narrative from a senior U.S. Intelligence "
            "Community official describing a multi-witness UAP encounter from a military helicopter "
            "in late 2025); five <strong>Department of Energy</strong> records tied to the U.S. nuclear "
            "weapons complex - enhanced PANTEX imagery, James Tuck correspondence from the 1970s, and a "
            "1986 Pajarito astronomers invitation (PANTEX assembly plant, Los Alamos via Tuck, and the "
            "Pajarito Plateau), plus a 1949 Los Alamos conference record and a 2015 Pantex incident "
            "report added in Release 04; an <strong>Intelligence Community analysis of the 2022 Colorado Springs "
            "UAP incident</strong> (ICA-UAP-D001, added in Release 03); and a <strong>U.S. Government "
            "compilation of Congressional and White House UFO-related constituent correspondence</strong> "
            "(USG-UAP-D001, Release 03); <strong>EOP-UAP-D001</strong>, a National Aeronautics and Space "
            "Council inquiry into a November 1963 incident at Bahia, Brazil, the first Executive Office "
            "of the President record in the disclosure (Release 05); and eight <strong>local law "
            "enforcement</strong> records from Colorado - four cellphone videos that local law enforcement "
            "submitted to the All-domain Anomaly Resolution Office, and a transcript of each recording's "
            "audio, which AARO removed from the released videos (Release 06). Release 09 added the first "
            "<strong>Federal Aviation Administration</strong> records, twelve SkyWatch incident reports "
            "dated 2015 to 2024, and two <strong>National Archives</strong> records from the George "
            "W. Bush Presidential Library (2004 and 2006). "
            "All files are public domain U.S. Government works under "
            "17 U.S.C. § 105."
        ),
        "meta_desc": (
            "@@NWORD@@ ODNI, Department of Energy, Executive Office of the President, local law enforcement, "
            "FAA, National Archives, and U.S. Government UAP files from the Trump 2026 PURSUE "
            "releases. ODNI-UAP-D001 USPER helicopter narrative, five DOE nuclear-complex files (PANTEX, "
            "Los Alamos, Pajarito), an IC analysis of the 2022 Colorado Springs incident, and "
            "Congressional/White House UFO correspondence, and Colorado police UFO videos. (CIA files are in their own section.)"
        ),
        "keywords": "ODNI UAP report, ODNI-UAP-D001, DOE UAP, Department of Energy UFO, PANTEX UAP, USPER UAP narrative, Colorado Springs UAP 2022, Congressional UFO correspondence, intelligence community UAP, PURSUE intel disclosure",
    },
    # NOTE: keep this entry LAST. build_site._category_page() breadcrumbs each
    # file to its FIRST matching category; agency hubs must win over this
    # type-based hub. Intro deliberately avoids hardcoded file counts (the page
    # header renders the live count) so it never joins the stale-count drift.
    {
        "slug": "videos",
        "title": "Pentagon & Government UFO Videos: Every PURSUE Video File, Indexed",
        "h1": "UFO & UAP Videos",
        "match": lambda f: f.get("type") == "video",
        "intro": (
            "Every video file in the Trump administration's PURSUE disclosure, in one place, ranked by "
            "the <a href='/methodology'>Anomalousness Index</a>. The bulk of the set is <strong>U.S. military "
            "sensor footage</strong> - the DOW-UAP-PR series of infrared (IR), electro-optical (EO), and "
            "short-wave infrared (SWIR) captures recorded from operational platforms and submitted to AARO, "
            "spanning the Eastern and Western United States, the Atlantic, the Mediterranean, the Middle East, "
            "and the Indo-Pacific. Alongside them: <strong>FBI-released orb videos</strong> from modern "
            "sightings, and <strong>NASA crew debriefing and interview footage</strong> reaching back to the "
            "Mercury, Gemini, and Apollo programs - including the Apollo 14 debriefings added in Release 04. "
            "Release 06 (September 2026) added the 1952 <a href='/files/dow-uap-pr159-historical-film-of-reported-ufos-utah-1952'>"
            "Tremonton, Utah film</a> and four cellphone videos that local law enforcement in Colorado "
            "submitted to AARO, released without their audio (war.gov published transcripts of it as "
            "separate documents). "
            "Some sensor videos ship with a paired debrief document describing the same event in the "
            "observer's own words; the most-discussed example is "
            "<a href='/dow-uap-pr116-explained'>DOW-UAP-PR116 and its Range Fouler debrief</a>. Every video "
            "is mirrored on this site and SHA-256 verified against war.gov's own bytes, so you can confirm "
            "the copy you're watching matches the government's. For the sensor-video series in depth, see "
            "<a href='/pursue-release-02-pentagon-videos'>our Release 02 Pentagon videos deep dive</a>."
        ),
        "meta_desc": (
            "Every UFO video in the Trump PURSUE disclosure: Pentagon infrared sensor captures (DOW-UAP-PR "
            "series), the 1952 Tremonton film, FBI orb videos, and NASA astronaut debriefing footage. Ranked by evidentiary weight, "
            "mirrored, SHA-256 verified against war.gov."
        ),
        "keywords": "Pentagon UFO videos, UAP videos, declassified UFO videos, war.gov UFO videos, DOW-UAP-PR videos, AARO sensor video, infrared UFO footage, FBI orb video, NASA UFO video, PURSUE videos, Trump UFO video release",
    },
]


def _pick_files(manifest: dict, match) -> list[dict]:
    files = [f for f in manifest["files"] if match(f)]
    files.sort(key=lambda f: (f.get("score") or {}).get("value") or 0, reverse=True)
    return files


def _file_card_html(f: dict) -> str:
    fid = _html.escape(f["id"])
    title = _html.escape(f.get("title") or fid)
    agency = _html.escape(f.get("agency") or "")
    ftype = _html.escape((f.get("type") or "").upper())
    score = (f.get("score") or {}).get("value")
    score_html = (
        f'<span class="score-pill">SCORE {score}</span>' if score is not None else ""
    )
    summary = _html.escape((f.get("summary") or "")[:200])
    return (
        f'<a class="cat-card" href="/files/{fid}">'
        f'<div class="cat-card-head"><span class="cat-tag">{agency} · {ftype}</span>{score_html}</div>'
        f'<h3>{title}</h3>'
        f'<p>{summary}</p>'
        f'</a>'
    )


def _page_html(cat: dict, files: list[dict], total: int) -> str:
    cat = _resolve(cat, files)
    canonical = f"{SITE_URL}/{cat['slug']}/"
    title_full = f"{cat['title']} | {SITE_NAME}"
    breadcrumbs = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "PURSUE Tracker", "item": f"{SITE_URL}/"},
            {"@type": "ListItem", "position": 2, "name": cat["h1"], "item": canonical},
        ],
    }
    item_list = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": cat["h1"],
        "numberOfItems": len(files),
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": i + 1,
                "url": f"{SITE_URL}/files/{f['id']}",
                "name": f.get("title") or f["id"],
            }
            for i, f in enumerate(files)
        ],
    }
    collection = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": cat["h1"],
        "description": cat["meta_desc"],
        "url": canonical,
        "isBasedOn": "https://www.war.gov/UFO/",
        "license": "https://www.usa.gov/government-works",
    }
    jsonld = json.dumps([breadcrumbs, item_list, collection], ensure_ascii=False)
    cards = "\n".join(_file_card_html(f) for f in files)
    # Cross-category + editorial internal links. The hub pages receive a
    # file->hub link from all 161 file-page breadcrumbs; this nav redistributes
    # that equity to the other hubs and the high-value editorial pages, and
    # lifts pageviews per session (more ad impressions).
    other_cats = "".join(
        f'<a class="explore-chip" href="/{c["slug"]}/">{_html.escape(c["h1"])}</a>'
        for c in CATEGORIES if c["slug"] != cat["slug"]
    )
    explore_nav = f"""  <nav class="cat-explore" aria-label="Explore the rest of the archive" style="margin:48px 0 8px;padding:28px;background:rgba(82,180,255,.04);border:1px solid rgba(82,180,255,.15);border-radius:10px">
    <h2 style="color:#fff;font-size:20px;margin-bottom:16px">Explore the rest of the PURSUE archive</h2>
    <div style="display:flex;flex-wrap:wrap;gap:10px;margin-bottom:18px">{other_cats}</div>
    <p style="color:#a8b8cc;font-size:14px;margin:0;line-height:1.9">
      <a href="/top-10" style="color:#52b4ff;text-decoration:none">Top 10 most anomalous</a> &nbsp;·&nbsp;
      <a href="/methodology" style="color:#52b4ff;text-decoration:none">How the scoring works</a> &nbsp;·&nbsp;
      <a href="/timeline" style="color:#52b4ff;text-decoration:none">Timeline 1947-2026</a> &nbsp;·&nbsp;
      <a href="/verdict" style="color:#52b4ff;text-decoration:none">The honest verdict</a> &nbsp;·&nbsp;
      <a href="/changes" style="color:#52b4ff;text-decoration:none">War.gov revision diff</a> &nbsp;·&nbsp;
      <a href="/faq" style="color:#52b4ff;text-decoration:none">FAQ</a>
    </p>
  </nav>"""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{_html.escape(title_full)}</title>
<meta name="description" content="{_html.escape(cat['meta_desc'])}">
<meta name="keywords" content="{_html.escape(cat['keywords'])}">
<meta name="robots" content="index, follow">
<link rel="canonical" href="{canonical}">

<meta property="og:type" content="website">
<meta property="og:title" content="{_html.escape(cat['title'])}">
<meta property="og:description" content="{_html.escape(cat['meta_desc'])}">
<meta property="og:url" content="{canonical}">
<meta property="og:image" content="{SITE_URL}/og-cover.svg">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:image" content="{SITE_URL}/og-cover.svg">
<meta name="twitter:title" content="{_html.escape(cat['title'])}">
<meta name="twitter:description" content="{_html.escape(cat['meta_desc'])}">

<script type="application/ld+json">{jsonld}</script>

<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;700&family=JetBrains+Mono:wght@400;700&display=swap" rel="stylesheet">
<link rel="stylesheet" href="/styles.css">
<!-- Google AdSense ownership verification + Auto Ads (pub-7264251466939264, activated 2026-05-22) -->
<meta name="google-adsense-account" content="ca-pub-7264251466939264">
<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-7264251466939264" crossorigin="anonymous"></script>
<!-- Privacy-friendly analytics by Plausible -->
<script async src="https://plausible.io/js/pa-ZDj9MJVwqhPZChU5a2Hhx.js"></script>
<script>
  window.plausible=window.plausible||function(){{(plausible.q=plausible.q||[]).push(arguments)}},plausible.init=plausible.init||function(i){{plausible.o=i||{{}}}};
  plausible.init()
</script>
<style>
  .cat-page{{max-width:1100px;margin:0 auto;padding:60px 24px}}
  .breadcrumb{{font-family:'JetBrains Mono',monospace;font-size:11px;letter-spacing:1.5px;color:#7a92b0;margin-bottom:24px}}
  .breadcrumb a{{color:#52b4ff;text-decoration:none}}
  .cat-page h1{{font-size:clamp(36px,5vw,56px);background:linear-gradient(180deg,#fff,#52b4ff);-webkit-background-clip:text;background-clip:text;color:transparent;letter-spacing:.01em;margin-bottom:14px}}
  .cat-lede{{font-size:18px;color:#dfe6ef;line-height:1.75;margin-bottom:24px;max-width:880px}}
  .cat-meta-row{{display:flex;gap:24px;flex-wrap:wrap;color:#a8b8cc;font-size:13px;font-family:'JetBrains Mono',monospace;letter-spacing:1px;margin-bottom:40px}}
  .cat-meta-row strong{{color:#52ffb4}}
  .cat-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:18px;margin-bottom:60px}}
  .cat-card{{display:block;padding:20px;background:rgba(10,15,28,.6);border:1px solid rgba(82,180,255,.15);border-radius:10px;text-decoration:none;transition:border-color .2s,transform .2s}}
  .cat-card:hover{{border-color:rgba(82,180,255,.4);transform:translateY(-2px)}}
  .cat-card-head{{display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;gap:10px}}
  .cat-tag{{font-family:'JetBrains Mono',monospace;font-size:10px;color:#52b4ff;letter-spacing:1.5px}}
  .score-pill{{font-family:'JetBrains Mono',monospace;font-size:10px;color:#52ffb4;background:rgba(82,255,180,.1);padding:3px 8px;border-radius:3px;letter-spacing:1px}}
  .cat-card h3{{color:#fff;font-size:16px;margin:0 0 8px;line-height:1.35;font-weight:600}}
  .cat-card p{{color:#a8b8cc;font-size:13px;margin:0;line-height:1.55}}
  .cat-back{{display:inline-block;margin-top:24px;color:#52b4ff;font-family:'JetBrains Mono',monospace;font-size:12px;letter-spacing:1px;text-decoration:none}}
  .explore-chip{{display:inline-block;padding:8px 14px;background:rgba(82,180,255,.08);border:1px solid rgba(82,180,255,.25);border-radius:6px;color:#dfe6ef;text-decoration:none;font-size:13px;font-weight:500}}
  .explore-chip:hover{{border-color:rgba(82,180,255,.5)}}
</style>
</head>
<body>
<div class="starfield" aria-hidden="true"></div>
<div class="grid-bg" aria-hidden="true"></div>

<main class="cat-page">
  <div class="breadcrumb"><a href="/">PURSUE Tracker</a> &nbsp;/&nbsp; {_html.escape(cat['h1'])}</div>
  <h1>{_html.escape(cat['h1'])}</h1>
  <div class="cat-meta-row">
    <span><strong>{len(files)}</strong> files</span>
    <span>Source: <a href="https://www.war.gov/UFO/" target="_blank" rel="noopener" style="color:#52b4ff;text-decoration:none">war.gov/UFO</a></span>
    <span>Released: May 8, 2026</span>
    <span>License: 17 U.S.C. § 105 (public domain)</span>
  </div>
  <p class="cat-lede">{cat['intro']}</p>
  <p class="cat-lede">Files below are sorted by <a href="/data/scoring-rubric.json" style="color:#52b4ff">Anomalousness Index</a> (highest evidentiary weight first). Each links to a full detail page with viewer, transcript (for videos), SHA-256 verification, and source link to war.gov.</p>

  <h2 class="sr-only">All files in {cat['h1']}</h2>
  <div class="cat-grid">
{cards}
  </div>

{explore_nav}

  <a class="cat-back" href="/">← BACK TO ALL {total} FILES</a>

  {_subscribe_block()}
</main>

<footer style="padding:48px 24px 60px;color:#7a92b0;font-size:13px;border-top:1px solid rgba(82,180,255,.1);margin-top:60px">
  <nav style="max-width:1000px;margin:0 auto;display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:28px" aria-label="Site">
    <div>
      <div style="font-family:'JetBrains Mono',monospace;font-size:11px;letter-spacing:1.5px;color:#52ffb4;margin-bottom:12px">BROWSE BY AGENCY</div>
      <a href="/fbi-ufo-files/" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">FBI UFO Files</a>
      <a href="/military-uap-files/" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">Pentagon / Military UAP</a>
      <a href="/nasa-ufo-photos/" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">NASA UFO Photos</a>
      <a href="/cia-ufo-files/" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">CIA UFO Files</a>
      <a href="/state-department-uap-cables/" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">State Dept Cables</a>
      <a href="/intel-and-doe-uap-files/" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">Intel &amp; DOE Files</a>
    </div>
    <div>
      <div style="font-family:'JetBrains Mono',monospace;font-size:11px;letter-spacing:1.5px;color:#52ffb4;margin-bottom:12px">ANALYSIS</div>
      <a href="/deep-dives" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">Deep-Dive Analysis (35)</a>
      <a href="/top-10" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">Top 10 Most Anomalous</a>
      <a href="/pursue-program" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">What Is PURSUE?</a>
      <a href="/methodology" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">Scoring Methodology</a>
      <a href="/verdict" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">The Honest Verdict</a>
    </div>
    <div>
      <div style="font-family:'JetBrains Mono',monospace;font-size:11px;letter-spacing:1.5px;color:#52ffb4;margin-bottom:12px">TOOLS</div>
      <a href="/search" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">Search All {total} Files</a>
      <a href="/timeline" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">Timeline 1948-2026</a>
      <a href="/verify" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">Verify vs war.gov</a>
      <a href="/uap-data-csv" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">uap-data.csv Mirror</a>
      <a href="/api" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">Data API (JSON)</a>
    </div>
    <div>
      <div style="font-family:'JetBrains Mono',monospace;font-size:11px;letter-spacing:1.5px;color:#52ffb4;margin-bottom:12px">ABOUT</div>
      <a href="/revisions" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">war.gov Change Log</a>
      <a href="/faq" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">FAQ</a>
      <a href="/glossary" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">Glossary</a>
      <a href="/about" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">About</a>
      <a href="/contact" style="display:block;color:#a8b8cc;text-decoration:none;margin-bottom:7px">Contact</a>
    </div>
  </nav>
  <p style="text-align:center;max-width:1000px;margin:40px auto 0;padding-top:24px;border-top:1px solid rgba(82,180,255,.08)">Independent tracker. Not affiliated with the U.S. Department of War. Source of record: <a href="https://www.war.gov/UFO/" target="_blank" rel="noopener" style="color:#52b4ff">war.gov/UFO</a></p>
</footer>
</body>
</html>
"""


def run() -> None:
    ensure_dirs()
    if not MANIFEST_PATH.exists():
        print("  (no manifest)")
        return
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    out_dir = GENERATED_DIR / "categories"
    out_dir.mkdir(parents=True, exist_ok=True)
    for cat in CATEGORIES:
        files = _pick_files(manifest, cat["match"])
        path = out_dir / f"{cat['slug']}.html"
        path.write_text(_page_html(cat, files, len(manifest["files"])), encoding="utf-8")
        print(f"  /{cat['slug']}/ -> {len(files)} files")
