import functools
import re
from collections import Counter
from pathlib import Path

import pandas as pd
import pytest

from eci_results.build import facts_before, same_seat
from eci_results.rules import CONTEST, derive
from eci_results.sources import read_eci_bye_page, read_eci_uncontested

RAW = Path("data/raw/eci_reports/adjourned")
GAPS = Path("data/tcpd_gaps.csv")
RELEASE = Path("data/release")


@pytest.mark.skipif(not RAW.exists(), reason="raw reports not present")
def test_bye_page_rows_equal_the_page_in_order():
    # Typed from LA_AS_52.htm; four Sex cells are blank (&nbsp;) on the page.
    frame = read_eci_bye_page(RAW / "eci_bye_1996_11/LA_AS_52.htm")
    sex = [s if isinstance(s, str) else None for s in frame["Sex"]]
    assert list(zip(frame["Candidate"], sex, frame["Votes"])) == [
        ("Atul Bora", "M", 54886), ("Akon Bora", None, 19930),
        ("Banamali Sarna", None, 7745), ("Rohen Teron", None, 1739),
        ("Mrityu8njoy Sarmah", None, 251)]  # fmt: skip
    assert set(frame["Poll_Date"]) == {"1996-10-11"}
    assert set(frame["Electors"]) == {161769}


@pytest.mark.skipif(not RAW.exists(), reason="raw reports not present")
def test_bye_page_reads_w_as_a_woman():
    # LA_AS_97.htm prints W for Sushila Hazarika and Rita Das.
    frame = read_eci_bye_page(RAW / "eci_bye_1996_11/LA_AS_97.htm")
    assert frame["Sex"].tolist() == ["F", "M", "M", "F", "M"]


@pytest.mark.skipif(not RAW.exists(), reason="raw reports not present")
def test_bye_page_with_a_vote_changed_fails(tmp_path):
    page = (RAW / "eci_bye_1996_11/LA_AS_52.htm").read_text(encoding="latin-1")
    broken = tmp_path / "LA_AS_52.htm"
    broken.write_text(page.replace("19930", "19931"), encoding="latin-1")
    with pytest.raises(SystemExit):
        read_eci_bye_page(broken)


@pytest.mark.skipif(not RAW.exists(), reason="raw reports not present")
def test_bye_page_without_total_row_checks_against_valid_votes():
    frame = read_eci_bye_page(RAW / "eci_bye_1997_02/UP-385-LA.html")
    assert frame["State_Name"].iloc[0] == "Uttar_Pradesh"
    assert frame["Constituency_Type"].iloc[0] == "SC"
    assert frame["Votes"].tolist() == [45043, 26418, 20111, 498, 391, 203, 50]


@pytest.mark.skipif(not RAW.exists(), reason="raw reports not present")
def test_uncontested_seats_are_those_with_one_contestant():
    frame = read_eci_uncontested(RAW / "arunachal_pradesh_1999/Statistical_Report.pdf")
    seats = zip(frame["Constituency_No"], frame["Candidate"], frame["Electors"])
    assert list(seats) == [
        (2, "THUPTEN TEMPA", 7476), (41, "RAJESH TACHO", 3710),
        (43, "MUKUT MITHI", 10343), (55, "T.L. RAJKUMAR", 8289)]  # fmt: skip
    assert frame["Votes"].eq(0).all() and frame["Party_Source"].eq("INC").all()


def test_unknown_sex_code_stops_and_blank_passes():
    from eci_results.sources import SEX, code

    assert code("W", SEX, "sex", "x") == "F"
    assert (
        code("&nbsp;", SEX, "sex", "x") is None and code(None, SEX, "sex", "x") is None
    )
    with pytest.raises(SystemExit, match="unknown sex code 'Q'"):
        code("Q", SEX, "sex", "x")


@pytest.mark.skipif(not RELEASE.exists(), reason="release files not built")
def test_year_month_term_and_poll_are_written_as_integers():
    import csv
    import gzip

    for path in sorted(RELEASE.glob("*.csv.gz")):
        with gzip.open(path, "rt") as handle:
            rows = csv.reader(handle)
            head = next(rows)
            cols = [head.index(c) for c in ["Year", "month", "Assembly_No", "Poll_No"]]
            for row in rows:
                assert all(row[i] == "" or row[i].isdigit() for i in cols), path


def test_party_label_follows_tcpd_in_the_nearest_year_in_the_state():
    from eci_results.build import era_label

    era = pd.DataFrame(
        [(3208, "Meghalaya", 1983, "HPD"), (3208, "Meghalaya", 2018, "HSPDP"),
         (3208, "Assam", 1983, "OTHER")],
        columns=["Party_ID", "State_Name", "Year", "Party"],
    )  # fmt: skip
    lookup = {"era": era}
    assert era_label(3208, "Meghalaya", 1983, lookup) == "HPD"
    assert era_label(3208, "Meghalaya", 2013, lookup) == "HSPDP"
    assert era_label(3208, "Sikkim", 1983, lookup) is None


def test_facts_come_from_the_same_boundaries_only():
    rows = pd.DataFrame(
        [
            {"State_Name": "X", "Year": y, "Poll_No": 0, "DelimID": d,
             "Constituency_No": 5, "Constituency_Name": n}
            for y, d, n in [(1972, 2, "OLD"), (1977, 3, "NEW"), (1985, 3, "NEWER")]
        ]
        + [{"State_Name": "X", "Year": 1980, "Poll_No": 0, "DelimID": 3,
            "Constituency_No": 6, "Constituency_Name": "OTHER"}]
    )  # fmt: skip
    # Seat 5 is missing in 1980; its facts are 1977's, not 1985's or 1972's.
    assert facts_before(rows, "X", 5, 1980)["Constituency_Name"] == "NEW"
    with pytest.raises(SystemExit):
        facts_before(rows, "X", 7, 1980)


def test_seat_names_allow_eci_spellings():
    assert same_seat("DERGAON", "DERGOAN")
    assert not same_seat("NAZIRA", "MARGHERITA")


SHILLONG = {"pdf_page": 113, "seat": 1, "name": "SHILLONG", "type": "GEN",
            "valid": 299206, "rejected": 12753, "polled": 311959}  # fmt: skip
ANNUAL = RAW / "eci_annual_report_1983"


@pytest.mark.skipif(not RAW.exists(), reason="raw reports not present")
def test_shillong_rows_equal_the_printed_rows_in_order():
    from eci_results.sources import read_eci_transcribed

    frame = read_eci_transcribed(
        ANNUAL / "First_Annual_Report_1983.pdf", ANNUAL / "shillong_1983.csv", SHILLONG
    )
    assert list(zip(frame["Party_Source"], frame["Votes"])) == [
        ("AHL", 87351), ("HPD", 70480), ("INC", 67311),
        ("IND", 41639), ("PDC", 27456), ("IND", 4969)]  # fmt: skip


@pytest.mark.skipif(not RAW.exists(), reason="raw reports not present")
def test_shillong_transcription_with_two_votes_swapped_fails(tmp_path):
    # Lyngdoh's and Tariang's votes swapped: same count, sum and maximum.
    from eci_results.sources import read_eci_transcribed

    rows = pd.read_csv(ANNUAL / "shillong_1983.csv")
    rows.loc[[1, 2], "votes"] = rows.loc[[2, 1], "votes"].to_numpy()
    broken = tmp_path / "shillong_1983.csv"
    rows.to_csv(broken, index=False)
    with pytest.raises(SystemExit):
        read_eci_transcribed(ANNUAL / "First_Annual_Report_1983.pdf", broken, SHILLONG)


def test_indian_digit_grouping():
    from eci_results.sources import indian

    assert [indian(n) for n in (587, 4969, 87351, 299206, 1209486)] == [
        "587", "4,969", "87,351", "2,99,206", "12,09,486"]  # fmt: skip


def test_assam_1980_lok_sabha_is_listed_seat_by_seat():
    gaps = pd.read_csv(GAPS, dtype={"seat": str})
    assam = gaps[gaps["election"].eq("lok_sabha") & gaps["state"].eq("Assam")]
    assert sorted(assam["seat"].astype(int)) == list(range(3, 15))
    completed = assam[assam["outcome"].str.contains("completed in 1983")]
    assert sorted(completed["seat"].astype(int)) == [3, 4, 7, 11, 12]


def built_pre2008():
    frames = []
    for election, name in [("assembly", "AE"), ("lok_sabha", "GE")]:
        rows = pd.read_csv(RELEASE / f"{name}_missing_before_2008.csv.gz")
        frames.append(rows.assign(election=election))
    return pd.concat(frames, ignore_index=True)


@pytest.mark.skipif(not RELEASE.exists(), reason="release files not built")
def test_every_added_seat_is_built_with_its_candidates_and_nothing_else():
    from eci_results.build import added_mismatches

    gaps = pd.read_csv(GAPS, dtype={"seat": str})
    assert added_mismatches(gaps, built_pre2008()) == []


@pytest.mark.skipif(not RELEASE.exists(), reason="release files not built")
def test_dropping_five_of_shillongs_rows_is_caught():
    from eci_results.build import added_mismatches

    gaps = pd.read_csv(GAPS, dtype={"seat": str})
    rows = built_pre2008()
    shillong = rows.index[rows["State_Name"].eq("Meghalaya")]
    problems = added_mismatches(gaps, rows.drop(shillong[1:]))
    assert len(problems) == 1 and "expects 6 rows, built 1" in problems[0]


# Term of each added seat, typed from the sources: (Assembly_No, Year, month,
# Poll_No). Unopposed seats carry their general election's; by-elections the
# poll's year and month.
TERMS = {
    ("Arunachal_Pradesh", 41): (6, 1999, 10, 0),
    ("Arunachal_Pradesh", 3): (7, 2004, 10, 0),
    ("Arunachal_Pradesh", 4): (7, 2004, 10, 0),
    ("Arunachal_Pradesh", 15): (7, 2004, 10, 0),
    ("Sikkim", 12): (6, 2004, 5, 0),
    ("Sikkim", 13): (6, 2004, 5, 0),
    ("Sikkim", 14): (6, 2004, 5, 0),
    ("Sikkim", 25): (6, 2004, 5, 0),
    ("Assam", 52): (10, 1996, 10, 1),
    ("Assam", 97): (10, 1996, 10, 1),
    ("Assam", 104): (10, 1996, 10, 1),
    ("Assam", 124): (10, 1996, 10, 1),
    ("Uttar_Pradesh", 385): (13, 1997, 2, 1),
    ("Meghalaya", 1): (7, 1983, 2, 1),
}


@functools.lru_cache(maxsize=None)
def source_rows(index):
    """One pre2008 item's rows as its reader gives them (read once per run)."""
    import json

    from eci_results.sources import READERS, read_eci_transcribed

    item = json.loads(Path("data/source.json").read_text())["pre2008"][index]
    if item["format"] == "eci_transcribed":
        source = read_eci_transcribed(
            item["path"], item["transcription"]["path"], item["printed"]
        )
    else:
        source = READERS[item["format"]](item["path"])
    return item, source[source["Constituency_No"].eq(item["seat"])]


# Typed from TCPD-PPI for the parties these rows print (LSP stays unmatched).
PARTY_IDS = {"INC": 3482, "AGP": 978, "BJP": 1605, "CPI": 2444, "AIIC(T)": 8871,
             "SDF": 7925, "BSP": 16651, "SP": 7425, "KVP": 11403, "AHL": 817,
             "HPD": 3208, "PDC": 6259, "IND": 10809, "LSP": None}  # fmt: skip
# Each added seat's name in TCPD (data/tcpd_gaps.csv); all are on DelimID 3.
SEAT_NAMES = {
    (r.state, int(r.seat)): r.name
    for r in pd.read_csv(GAPS, dtype={"seat": str}).itertuples()
    if r.outcome.startswith("added")
}
DERIVED = ["Position", "Valid_Votes", "N_Cand", "Vote_Share_Percentage", "Margin",
           "Margin_Percentage", "Deposit_Lost", "Turnout_Percentage"]  # fmt: skip


def release_problems(rows):
    """Where the built pre-2008 rows differ from their sources: each seat's
    candidates, sex, votes and party code as the source prints them (every
    new row keeps the printed code), and its term."""
    import json

    problems = []
    items = json.loads(Path("data/source.json").read_text())["pre2008"]
    for index in range(len(items)):
        item, source = source_rows(index)
        built = rows[
            rows["State_Name"].eq(item["state"])
            & rows["Constituency_No"].eq(item["seat"])
        ]

        def cells(frame, party):
            sex = [s if isinstance(s, str) else None for s in frame["Sex"]]
            return sorted(
                zip(frame["Candidate"], sex, frame["Votes"].astype(int), frame[party]),
                key=str,
            )

        for col in ["Sex", "Age", "Candidate_Type"]:
            if col not in source:
                source = source.assign(**{col: None})
        if cells(built, "Party") != cells(source, "Party_Source"):
            problems.append(f"{item['state']} {item['seat']}: rows differ from source")
        label = f"{item['state']} {item['seat']}"
        for col in ["Electors", "Age", "Candidate_Type"]:
            if same(built, source, col) is False:
                problems.append(f"{label}: {col} differs from source")
        ids = {PARTY_IDS.get(code) for code in built["Party"]}
        if {float(i) if i is not None else None for i in ids} != {
            None if pd.isna(i) else float(i) for i in built["Party_ID"]
        }:
            problems.append(f"{label}: Party_ID")
        facts = built[["Constituency_Name", "Constituency_Type", "DelimID"]]
        want = (
            SEAT_NAMES[(item["state"], item["seat"])],
            source["Constituency_Type"].iloc[0],
            3,
        )
        if set(map(tuple, facts.to_numpy().tolist())) != {want}:
            problems.append(f"{label}: seat facts {facts.drop_duplicates().to_numpy()}")
        cols = ["Assembly_No", "Year", "month", "Poll_No"]
        terms = set(map(tuple, built[cols].astype(int).to_numpy().tolist()))
        if terms != {TERMS[(item["state"], item["seat"])]}:
            problems.append(f"{item['state']} {item['seat']}: term {terms}")
    rederived = derive(rows.drop(columns=DERIVED), CONTEST)
    key = ["State_Name", "Constituency_No", "Candidate"]
    mine = rows.sort_values(key)[key + DERIVED].reset_index(drop=True)
    again = rederived.sort_values(key)[key + DERIVED].reset_index(drop=True)
    for col in DERIVED:
        if not mine[col].equals(again[col]):
            problems.append(f"{col} differs from TCPD's rule")
    return problems


def same(built, source, col):
    """Whether a column's values per candidate agree (None if the source
    lacks the column)."""
    if source[col].isna().all():
        return built[col].isna().all()
    a = dict(zip(built["Candidate"], built[col]))
    b = dict(zip(source["Candidate"], source[col]))
    return all(
        (pd.isna(a[c]) and pd.isna(b[c])) or (str(a[c]).removesuffix(".0") == str(b[c]))
        for c in b
    )


@pytest.mark.skipif(not RELEASE.exists(), reason="release files not built")
def test_release_rows_equal_their_sources():
    assert release_problems(built_pre2008()) == []


@pytest.mark.skipif(not RELEASE.exists(), reason="release files not built")
@pytest.mark.parametrize(
    "break_it",
    [
        # Shillong's second and third candidates with their votes swapped.
        lambda r: r.assign(
            Votes=r["Votes"].where(
                ~r["Candidate"].isin(["Wilford M. Lyngdoh", "J. E. Tariang"]),
                r["Candidate"].map(
                    {"Wilford M. Lyngdoh": 67311, "J. E. Tariang": 70480}
                ),
            )
        ),
        lambda r: r.assign(Party=r["Party"].replace("HPD", "HSPDP")),
        lambda r: r.assign(Sex=None),
        lambda r: r.assign(Assembly_No=r["Assembly_No"] + 1),
        lambda r: r.assign(month=1),
        lambda r: r.assign(Sex=r["Sex"].replace("F", "W")),
        lambda r: r.assign(Electors=r["Electors"] + 1000),
        lambda r: r.assign(Age=r["Age"] + 10),
        lambda r: r.assign(Candidate_Type=r["Candidate_Type"].replace("ST", "GEN")),
        lambda r: r.assign(Party_ID=r["Party_ID"].replace(3482, 1605)),
        lambda r: r.assign(
            Constituency_Name=r["Constituency_Name"]
            .replace("GAUHATI", "GUWAHATI")
            .replace("DISPUR", "GUWAHATI")
        ),
        lambda r: r.assign(DelimID=4),
        lambda r: r.assign(
            Constituency_Type=r["Constituency_Type"].replace("GEN", "SC")
        ),
        lambda r: r.assign(Margin=r["Margin"] + 1),
        lambda r: r.assign(Vote_Share_Percentage=r["Vote_Share_Percentage"] + 1),
        lambda r: r.assign(Deposit_Lost=r["Deposit_Lost"].replace({"yes": "no"})),
        lambda r: r.assign(Position=r["Position"].replace({2: 3, 3: 2})),
        lambda r: r.assign(Valid_Votes=r["Valid_Votes"] + 1),
    ],
)
def test_broken_release_rows_are_caught(break_it):
    assert release_problems(break_it(built_pre2008())) != []


@pytest.mark.skipif(not RAW.exists(), reason="raw reports not present")
def test_shillong_transcription_with_a_misspelt_name_fails(tmp_path):
    from eci_results.sources import read_eci_transcribed

    rows = pd.read_csv(ANNUAL / "shillong_1983.csv")
    rows.loc[0, "candidate"] = "Bajubon R. Kharlukki"
    broken = tmp_path / "shillong_1983.csv"
    rows.to_csv(broken, index=False)
    with pytest.raises(SystemExit):
        read_eci_transcribed(ANNUAL / "First_Annual_Report_1983.pdf", broken, SHILLONG)


@pytest.mark.skipif(not RAW.exists(), reason="raw reports not present")
def test_every_adjourned_file_matches_its_manifest_hash():
    import hashlib

    manifest = pd.read_csv(RAW / "MANIFEST.csv")
    wrong = [
        p
        for p, sha in zip(manifest["path"], manifest["sha256"])
        if hashlib.sha256((RAW / p).read_bytes()).hexdigest() != sha
    ]
    assert wrong == []


@pytest.mark.skipif(not RAW.exists(), reason="raw reports not present")
def test_kulu_1990_is_the_gap_between_party_and_seat_tables():
    # Kulu (seat 56) has no page in ECI's 1990 Himachal report. Its party
    # table less its 67 seat tables leaves one seat: data/tcpd_gaps.csv.
    import pdfplumber

    with pdfplumber.open(RAW / "himachal_pradesh_1990/Statistical_Report.pdf") as pdf:
        text = [p.extract_text() or "" for p in pdf.pages]
    table = next(t for t in text if "PERFORMANCE OF POLITICAL PARTIES" in t)
    party = {
        m[1]: (int(m[2]), int(m[3]), int(m[4]))
        for m in re.finditer(r"^\d+\. (\S+) (\d+) (\d+) \d+ (\d+) ", table, re.M)
    }
    seats, contested, won, votes = [], Counter(), Counter(), Counter()
    # Only the first page of Detailed Results carries the heading.
    start = next(i for i, t in enumerate(text) if "DETAILED RESULTS" in t)
    for page in text[start:]:
        for line in page.splitlines():
            if m := re.match(r"Constituency : (\d+)\.", line):
                seats.append(int(m[1]))
            elif m := re.match(r"(\d+)\. .+ [MF] (\S+) (\d+) [\d.]+%$", line):
                contested[m[2]] += 1
                votes[m[2]] += int(m[3])
                won[m[2]] += m[1] == "1"
    assert sorted(seats) == [s for s in range(1, 69) if s != 56]
    assert set(contested) <= set(party)
    gap = {
        p: (c - contested[p], w - won[p], v - votes[p])
        for p, (c, w, v) in party.items()
        if (c, w, v) != (contested[p], won[p], votes[p])
    }
    assert gap == {
        "BJP": (1, 1, 20511), "INC": (1, 0, 20303), "CPM": (1, 0, 631),
        "BSP": (1, 0, 298), "DDP": (1, 0, 298), "IND": (3, 0, 1071)}  # fmt: skip
    gaps = pd.read_csv(GAPS, dtype={"seat": str})
    kulu = gaps.loc[gaps["state"].eq("Himachal_Pradesh") & gaps["seat"].eq("56")]
    assert kulu["outcome"].tolist() == [WITH_GENERAL]
    for figure in ["454", "2,054,898", "446", "2,011,786", "20,511", "20,303"]:
        assert figure in kulu["evidence"].iloc[0]


WITH_GENERAL = "not added: polled with the general election, no candidate results"
LATER = "not added: polled later, no candidate results"


def test_seats_found_in_other_records_are_classed_by_them():
    gaps = pd.read_csv(GAPS, dtype={"seat": str})
    key = gaps["election"] + " " + gaps["state"] + " " + gaps["year"].astype(str)
    classed = {
        o: sorted(
            key[gaps["outcome"].eq(o)] + " " + gaps["seat"][gaps["outcome"].eq(o)]
        )
        for o in (WITH_GENERAL, LATER)
    }
    assert classed[WITH_GENERAL] == sorted(
        [f"assembly Manipur 1990 {s}" for s in (1, 2, 4, 5, 20, 21)]
        + ["assembly Himachal_Pradesh 1990 56"]
    )
    assert classed[LATER] == sorted([
        "assembly Punjab 2007 12", "assembly Uttarakhand 2007 59",
        "assembly Odisha 1974 58", "assembly Uttar_Pradesh 1974 207",
        "lok_sabha Uttar_Pradesh 1991 80"])  # fmt: skip


@pytest.mark.skipif(not RAW.exists(), reason="raw reports not present")
def test_manipur_1990_winners_equal_the_assembly_list():
    # The Assembly's list of members, 5th Assembly: each missing seat's winner
    # and party, declared 13/02/1990, as data/tcpd_gaps.csv's evidence says.
    import html

    page = (RAW / "manipur_assembly_1990/Former_Members_5th_Assembly.html").read_text(
        encoding="utf-8", errors="ignore"
    )
    cells = re.sub(r"\s*\|[\s|]*", "|", html.unescape(re.sub(r"<[^>]+>", "|", page)))
    row = r"\|(\d+)\|([^|]+)\|([^|]+)\|([^|]+)\|(\d\d/\d\d/\d{4})\|"
    listed = {int(m[1]): m for m in re.finditer(row, cells)}
    assert sorted(listed) == list(range(1, 61))
    gaps = pd.read_csv(GAPS, dtype={"seat": str})
    manipur = gaps[gaps["state"].eq("Manipur") & gaps["year"].eq(1990)]
    assert sorted(manipur["seat"].astype(int)) == [1, 2, 4, 5, 20, 21]
    for seat, evidence in zip(manipur["seat"].astype(int), manipur["evidence"]):
        m = listed[seat]
        party = m[4].replace(".", "").replace(" ", "")
        assert f"{m[3]} ({party})" in evidence
        assert m[5] == "13/02/1990" and "declared on 13/02/1990" in evidence
