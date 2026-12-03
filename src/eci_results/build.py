"""Lok Sabha 2024 and assembly 2024-2026 results in TCPD's column layout.

Every column TCPD publishes is present, in TCPD's order and coding. Each is
filled one of four ways, and only where the result is TCPD's quantity:

- from the source: Candidate, Votes, constituency number and name; for the
  2024 Lok Sabha also Sex, Age, Candidate_Type and Electors (ECI report 33);
- by TCPD's own rules (rules.py): Position, Valid_Votes, N_Cand,
  Vote_Share_Percentage, Margin, Margin_Percentage, Deposit_Lost,
  Turnout_Percentage;
- from the seat's previous TCPD general election: Constituency_Type,
  Sub_Region, District_Name, DelimID, and Assembly_No plus one; seats
  redrawn since (Assam, Jammu and Kashmir) take DelimID 5 and no other
  seat facts;
- from TCPD's party list (TCPD-PPI): Party (TCPD's abbreviation) and
  Party_ID, where the party existed by 2021.

Left empty: ENOP (see rules.py), Party_Type_TCPD (ECI recognition at each
election, not in PPI), pid and the career columns built from it, education
and profession. Writes data/release/ and MANIFEST.json.

    python -m eci_results.build
"""

import difflib
import json
import re
from pathlib import Path

import pandas as pd

from eci_results import byelections
from eci_results.fetch import SOURCE, check, sha256
from eci_results.rules import CONTEST, derive
from eci_results.sources import READERS, read_eci_transcribed, tcpd_state

RELEASE = Path("data/release")
MANIFEST = Path("MANIFEST.json")
ALIASES = Path("data/party_aliases.csv")
README = Path("README.md")
GZIP = {"method": "gzip", "mtime": 0}
ELECTION_TYPE = {
    "lok_sabha": "Lok Sabha Election (GE)",
    "assembly": "State Assembly Election (AE)",
}
TCPD_FILE = {"lok_sabha": "tcpd_GE", "assembly": "tcpd_AE"}
OUTPUT = {"lok_sabha": "GE_2024.csv.gz", "assembly": "AE_2023_2026.csv.gz"}
ADJOURNED_OUTPUT = "AE_adjourned_2016_2023.csv.gz"
MISSING_OUTPUT = {
    "lok_sabha": "GE_missing_before_2008.csv.gz",
    "assembly": "AE_missing_before_2008.csv.gz",
}
GAPS = Path("data/tcpd_gaps.csv")
INTEGER_COLUMNS = ["Year", "month", "Assembly_No", "Poll_No"]
UNOPPOSED_OUT = RELEASE / "unopposed_check.csv"
ADJOURNED_RAW = Path("data/raw/eci_reports/adjourned")
BY_OUTPUT = {
    "lok_sabha": "GE_byelections_2022_2026.csv.gz",
    "assembly": "AE_byelections_2022_2026.csv.gz",
}
# A by-election's seat name must be this close to its term's general election
# (difflib ratio of the name keys), or the seat number is suspect.
SEAT_NAME_MATCH = 0.7
# TCPD-PPI's IDs for independents and NOTA.
IND_ID, NOTA_ID = 10809, 5897
# Seats redrawn since TCPD's last election there: J&K and Ladakh in 2022,
# Assam in 2023. Seat-level facts cannot be carried across a redrawing.
REDRAWN = {"Jammu_&_Kashmir", "Ladakh", "Assam"}
# TCPD's DelimID runs 1 to 4, one per national delimitation; 4 covers 2008 on.
# The two redrawings since are new boundary sets, so they take the next code.
# Ladakh is one seat whose boundary is its territory, and stays empty: TCPD
# files it under Jammu and Kashmir.
NEW_DELIM = {"Jammu_&_Kashmir": 5, "Assam": 5}
EXPECTED_SEATS = {"Assam": 126, "Jammu_&_Kashmir": 90}
# The two seats of Dadra & Nagar Haveli and Daman & Diu, merged in 2020,
# and their TCPD (state, seat number) before the merger.
MERGED = "Dadra_&_Nagar_Haveli_&_Daman_&_Diu"
CARRY_FROM = {
    (MERGED, 1): ("Daman_&_Diu", 1),
    (MERGED, 2): ("Dadra_&_Nagar_Haveli", 1),
}
SURAT = 24
SEAT_FACTS = ["DelimID", "Constituency_Type", "Sub_Region", "District_Name"]


def key(text):
    """Comparison key for constituency and party names."""
    text = str(text).upper().replace("&", " AND ")
    return re.sub(r"[^A-Z0-9]", "", re.sub(r"\((SC|ST)\)", "", text))


def read_tcpd(item):
    """TCPD's file; its header is the column order this repository copies."""
    tcpd = pd.read_csv(check(item), low_memory=False)
    return tcpd[tcpd["Poll_No"] == 0]


def last_election(tcpd, state):
    """Each seat's facts from the state's latest TCPD general election.

    A seat missing from that election is taken from the one before, on the
    same boundaries: Odisha's seat 96 (Patkura) voted late in 2019 and is not
    in TCPD's 2019 rows. Only missing seats fall back, because a state split
    (Andhra Pradesh, 2014) renumbers seats under the same DelimID.
    """
    rows = tcpd[(tcpd["State_Name"] == state) & (tcpd["DelimID"] == 4)]
    cols = [c for c in SEAT_FACTS + ["Assembly_No", "Constituency_Name"] if c in rows]
    year = rows["Year"].max()
    latest = rows[rows["Year"] == year].drop_duplicates("Constituency_No")
    seats = latest.set_index("Constituency_No")[cols]
    missing = set(range(1, int(seats.index.max()) + 1)) - set(seats.index)
    earlier = rows[rows["Constituency_No"].isin(missing) & (rows["Year"] < year)]
    earlier = earlier.sort_values("Year").drop_duplicates(
        "Constituency_No", keep="last"
    )
    seats = pd.concat([seats, earlier.set_index("Constituency_No")[cols]])
    seats["Assembly_No"] = latest["Assembly_No"].max()
    return seats.sort_index()


def carry_assembly(frame, tcpd, state):
    seats = last_election(tcpd, state)
    # J&K's 2024 assembly is the Union Territory's first, but TCPD keeps one
    # State_Name, whose 1962 assembly is already number 1; it continues at 11.
    frame["Assembly_No"] = seats["Assembly_No"].max() + 1
    if state in NEW_DELIM:
        frame["DelimID"] = NEW_DELIM[state]
    if state not in REDRAWN:
        for col in seats.columns.drop(["Assembly_No", "Constituency_Name"]):
            carried = frame["Constituency_No"].map(seats[col])
            if col == "Constituency_Type" and col in frame:
                # ECI's report prints the reservation; it must agree with TCPD's.
                differ = frame[col].ne(carried) & carried.notna()
                if differ.any():
                    seats_off = sorted(frame.loc[differ, "Constituency_No"].unique())
                    raise SystemExit(
                        f"{state}: seat type differs from TCPD in {seats_off}"
                    )
                continue
            frame[col] = carried
        # Sources without seat names (the azadecon scrape) take TCPD's.
        named = frame["Constituency_Name"].fillna(
            frame["Constituency_No"].map(seats["Constituency_Name"])
        )
        frame["Constituency_Name"] = named
    return frame


def number_lok_sabha(frame, numbers, tcpd):
    """Number report 33's seats by their order within each state.

    Report 33 lists each state's seats in seat-number order but prints no
    number. Surat (Gujarat 24), won unopposed, is not in the report, so the
    Gujarat seats after it move up one. Two checks stop the build: the order
    must equal TCPD's 2019 number for every seat matched by name outside the
    redrawn states, and its first digit must equal the scraped results site's
    seat number, which india-votes-data cut to one digit.
    """
    seats = frame.drop_duplicates(["State_Name", "Constituency_Name"]).copy()
    seats["Constituency_No"] = seats.groupby("State_Name").cumcount() + 1
    after_surat = seats["State_Name"].eq("Gujarat") & seats["Constituency_No"].ge(SURAT)
    seats.loc[after_surat, "Constituency_No"] += 1
    seats["name_key"] = seats["Constituency_Name"].map(key)

    latest = tcpd[tcpd["Year"] == tcpd["Year"].max()].copy()
    latest["name_key"] = latest["Constituency_Name"].map(key)
    known = seats.merge(
        latest.drop_duplicates(["State_Name", "Constituency_No"])[
            ["State_Name", "name_key", "Constituency_No"]
        ],
        on=["State_Name", "name_key"],
        suffixes=("", "_tcpd"),
    )
    known = known[~known["State_Name"].isin(REDRAWN)]
    off = known["Constituency_No"].ne(known["Constituency_No_tcpd"])
    if off.any():
        raise SystemExit(
            f"seat order differs from TCPD: {known[off].to_dict('records')}"
        )

    site = pd.read_csv(numbers, sep=";").drop_duplicates(["State", "Constituency"])
    site["State_Name"] = site["State"].map(tcpd_state)
    site["name_key"] = site["Constituency"].map(key)
    both = seats.merge(site, on=["State_Name", "name_key"])
    first = both["Constituency_No"].astype(str).str[0]
    if first.ne(both["Constituency ID"].astype(str)).any() or len(both) < 530:
        raise SystemExit("seat order disagrees with the results site's numbers")

    number = seats.set_index(["State_Name", "Constituency_Name"])["Constituency_No"]
    index = pd.MultiIndex.from_arrays([frame["State_Name"], frame["Constituency_Name"]])
    frame["Constituency_No"] = number.reindex(index).to_numpy()
    return frame


def carry_lok_sabha(frame, tcpd):
    latest = tcpd[tcpd["Year"] == tcpd["Year"].max()]
    seats = latest.drop_duplicates(["State_Name", "Constituency_No"])
    seats = seats.set_index(["State_Name", "Constituency_No"])
    frame["Assembly_No"] = latest["Assembly_No"].max() + 1
    origin = [
        CARRY_FROM.get((s, n), (s, n))
        for s, n in zip(frame["State_Name"], frame["Constituency_No"])
    ]
    index = pd.MultiIndex.from_tuples(origin)
    for col in [c for c in SEAT_FACTS if c in seats]:
        frame[col] = seats[col].reindex(index).to_numpy()
    frame.loc[frame["State_Name"].isin(REDRAWN), SEAT_FACTS[:3]] = pd.NA
    frame["DelimID"] = frame["State_Name"].map(NEW_DELIM).fillna(frame["DelimID"])
    return frame


def compact(text):
    """Abbreviation key: punctuation and spaces dropped, case kept."""
    return re.sub(r"[^A-Za-z0-9]", "", str(text))


TIERS = [
    ("exact", str),
    ("compact", compact),
    ("any case", lambda t: compact(t).upper()),
]


def letters(text):
    return re.sub(r"[^A-Z]", "", str(text).upper())


def eci_party_names(report, scrape):
    """ECI's full name for each party abbreviation in the 2024 Lok Sabha.

    Report 33 prints abbreviations; ECI's results site, as india-votes-data
    scraped it, prints full names for the same candidates. The two are joined
    on state and candidate name, and an abbreviation keeps its most common
    full name when at least 90% of its candidates agree on it.
    """
    report = pd.read_csv(report)
    report.columns = report.columns.str.strip()
    site = pd.read_csv(scrape, sep=";")
    person = (
        report["State Name"].map(letters) + "|" + report["Candidate Name"].map(letters)
    )
    site["person"] = site["State"].map(letters) + "|" + site["Candidate"].map(letters)
    pairs = pd.DataFrame({"abbr": report["Party Name"], "person": person}).merge(
        site.drop_duplicates("person")[["person", "Party"]], on="person"
    )
    share = pairs.groupby("abbr")["Party"].value_counts(normalize=True)
    top = share.groupby(level=0).head(1).reset_index(name="share")
    top = top[top["share"].ge(0.9) & ~top["Party"].isin(["Independent", "NOTA"])]
    return dict(zip(top["abbr"], top["Party"].str.strip()))


def party_lookup(ppi, tcpd, eci_names):
    """Everything needed to match a printed party label to a TCPD Party_ID.

    Labels are TCPD's own printed label for each Party_ID (CPM, not PPI's
    CPIM). Candidates come from PPI's abbreviations at three strictness
    levels (TIERS) and from PPI's names; data/party_aliases.csv holds checked
    matches that override them. A label with a full name from ECI
    (eci_party_names) is matched by that name only, because PPI's
    abbreviations are reused across parties: to ECI, KRS is the Karnataka
    Rashtra Samithi; in PPI, the Karnataka Rajya Ryota Sangha.
    """
    ppi = ppi[ppi["Party_ID"].notna()]
    recent = pd.concat(tcpd.values())
    recent = recent[recent["Year"].between(2014, 2023) & recent["Party_ID"].notna()]
    printed = recent.groupby("Party_ID")["Party"].agg(lambda s: s.mode().iloc[0])
    label = ppi.drop_duplicates("Party_ID", keep="last").set_index("Party_ID")
    label = printed.reindex(label.index).fillna(label["Frequent_Abbreviation"])
    abbrs = [
        (a, pid)
        for text, pid in zip(ppi["Abbreviations"], ppi["Party_ID"])
        for a in str(text).split("|")
    ]
    index = {}
    for tier, norm in TIERS:
        table = pd.DataFrame([(norm(a), pid) for a, pid in abbrs], columns=["k", "id"])
        index[tier] = table.drop_duplicates().groupby("k")["id"].agg(list).to_dict()
    names = pd.DataFrame({"k": ppi["Party_Name"].map(key), "id": ppi["Party_ID"]})
    index["name"] = names.drop_duplicates().groupby("k")["id"].agg(list).to_dict()
    aliases = pd.read_csv(ALIASES)
    every = pd.concat(tcpd.values())
    every = every[every["Party_ID"].notna()]
    era = (
        every.groupby(["Party_ID", "State_Name", "Year"])["Party"]
        .agg(lambda s: s.mode().iloc[0])
        .reset_index()
    )
    return {
        "label": label.to_dict(),
        "era": era,
        "alias": dict(zip(aliases["source_name"].map(key), aliases["Party_ID"])),
        "index": index,
        "states": ppi.groupby("Party_ID")["State_Name"].agg(set).to_dict(),
        "size": recent["Party_ID"].value_counts().to_dict(),
        "eci_name": eci_names,
    }


def era_label(pid, state, year, lookup):
    """TCPD's own label for a party in a state at the election nearest `year`
    (the earlier one on a tie), for rows before 2014: HPD in Meghalaya, 1983,
    where TCPD's 2014-2023 rows print HSPDP. None if TCPD has no row for the
    party in that state."""
    era = lookup["era"]
    rows = era[era["Party_ID"].eq(pid) & era["State_Name"].eq(state)]
    if rows.empty:
        return None
    gap = (rows["Year"] - year).abs()
    nearest = rows.assign(gap=gap).sort_values(["gap", "Year"]).iloc[0]
    return nearest["Party"]


def load_parties(source, tcpd):
    """party_lookup from the pinned PPI, report 33 and results-site files."""
    ref = source["reference"]
    report = next(i for i in source["results"] if i["format"] == "eci_report")
    names = eci_party_names(check(report), check(ref["ls_2024_numbers"]))
    return party_lookup(pd.read_csv(check(ref["ppi"])), tcpd, names)


def match_party(text, state, lookup):
    """(Party_ID, tier, number of candidate parties) for one printed label."""
    full = lookup["eci_name"].get(text)
    for name in [text] + ([full] if full else []):
        alias = lookup["alias"].get(key(name))
        if alias is not None:
            return alias, "alias", 1
    if full:
        tiers = [("ECI name", "name", key(full))]
    else:
        tiers = [(t, t, norm(text)) for t, norm in TIERS] + [
            ("name", "name", key(text))
        ]
    for tier, table, k in tiers:
        found = lookup["index"][table].get(k)
        if not found:
            continue
        # Prefer a party PPI records in this state, then the more common one.
        best = max(
            found,
            key=lambda pid: (
                state in lookup["states"].get(pid, ()),
                lookup["size"].get(pid, 0),
            ),
        )
        return best, tier, len(found)
    return None, "unmatched", 0


def map_parties(frame, lookup):
    source = frame["Party_Source"].astype(str)
    pairs = pd.DataFrame({"text": source, "state": frame["State_Name"]})
    matches = {
        (t, st): match_party(t, st, lookup)
        for t, st in pairs.drop_duplicates().itertuples(index=False)
    }
    found = [matches[(t, st)] for t, st in zip(pairs["text"], pairs["state"])]
    frame["Party_ID"] = pd.Series(
        [f[0] for f in found], index=frame.index, dtype="float"
    )
    frame["Party_Match"] = [f[1] for f in found]
    frame["Party_Candidates"] = [f[2] for f in found]
    frame["Party"] = frame["Party_ID"].map(lookup["label"]).fillna(source)
    ind = source.str.upper().isin(["IND", "INDEPENDENT"])
    nota = source.eq("NOTA")
    frame.loc[ind, ["Party", "Party_ID", "Party_Match"]] = [
        "IND",
        IND_ID,
        "independent",
    ]
    frame.loc[nota, ["Party", "Party_ID", "Party_Match"]] = ["NOTA", NOTA_ID, "nota"]
    return frame


def build_election(item, tcpd, parties, numbers):
    frame = READERS[item["format"]](check(item))
    if frame["State_Name"].isna().all():
        frame["State_Name"] = item["state"]
    if "only_seats" in item:
        frame = frame[frame["Constituency_No"].isin(item["only_seats"])].copy()
    if item["election"] == "lok_sabha":
        frame = carry_lok_sabha(number_lok_sabha(frame, numbers, tcpd), tcpd)
    else:
        frame = carry_assembly(frame, tcpd, item["state"])
    frame = map_parties(frame, parties)
    frame["Year"], frame["month"], frame["Poll_No"] = item["year"], item["month"], 0
    frame["Election_Type"] = ELECTION_TYPE[item["election"]]
    for col in ["Electors", "Age", "Assembly_No"]:
        frame[col] = pd.to_numeric(frame.get(col), errors="coerce")
    for col in ["Sex", "Candidate_Type"]:
        if col not in frame:
            frame[col] = None
    return derive(frame, CONTEST)


def general_seats(generals):
    """Every seat of every general election, with its date, term and facts."""
    cols = ["State_Name", "Year", "month", "Assembly_No", "Constituency_No"]
    cols += ["Constituency_Name"] + SEAT_FACTS
    seats = generals.reindex(columns=cols).dropna(subset=["Constituency_No"])
    seats = seats.drop_duplicates(["State_Name", "Year", "month", "Constituency_No"])
    return seats.assign(start=seats["Year"] * 100 + seats["month"])


def byelection_tables(rows, generals, theirs, parties):
    """By-election candidates (byelections.read_cards) in TCPD's layout.

    Each by-election belongs to the term of the state's latest general election
    on or before its poll date, and takes that election's Assembly_No and seat
    facts, as TCPD's own by-election rows do. Poll_No numbers a seat's
    by-elections within the term, 1, 2, ..., after any TCPD already has (TCPD's
    rule, checked on its rows). Contests TCPD already has are left out.
    """
    out = {}
    for election, frame in rows.groupby("election"):
        seats = general_seats(generals[election])
        # The card's count of contesting candidates is in byelection_cards.csv;
        # TCPD's Contested counts a candidate's own contests, which cards lack.
        frame = (
            frame[~frame["In_TCPD"].astype(bool)]
            .drop(columns="Contested", errors="ignore")
            .copy()
        )
        frame["when"] = frame["Year"] * 100 + frame["month"]
        contest = ["State_Name", "Constituency_No", "Poll_Date"]
        facts, problems = [], []
        for c in frame.drop_duplicates(contest).itertuples():
            here = seats[
                seats["State_Name"].eq(c.State_Name)
                & seats["Constituency_No"].eq(c.Constituency_No)
            ]
            if here[here["Year"].eq(c.Year)]["start"].isna().any():
                problems.append(f"{c.State_Name} {c.Constituency_No}: general's month")
                continue
            before = here[here["start"] <= c.when].sort_values("start")
            if before.empty:
                problems.append(f"{c.State_Name} {c.Constituency_No}: no general")
                continue
            term = before.iloc[-1]
            theirs_name, ours = key(term["Constituency_Name"]), key(c.Constituency_Name)
            ratio = difflib.SequenceMatcher(None, theirs_name, ours).ratio()
            # SUAR is TCPD's SUAR TANDA: a name inside the other also matches.
            inside = ours in theirs_name or theirs_name in ours
            if ratio < SEAT_NAME_MATCH and not inside:
                problems.append(
                    f"{c.State_Name} {c.Constituency_No}: card says "
                    f"{c.Constituency_Name}, TCPD {term['Constituency_Name']}"
                )
            if c.Constituency_Type != term["Constituency_Type"] and pd.notna(
                term["Constituency_Type"]
            ):
                problems.append(
                    f"{c.State_Name} {c.Constituency_No}: type {c.Constituency_Type}, "
                    f"TCPD {term['Constituency_Type']}"
                )
            facts.append(
                {
                    **{col: getattr(c, col) for col in contest},
                    "Assembly_No": term["Assembly_No"],
                    **{
                        col: term[col]
                        for col in SEAT_FACTS + ["Constituency_Name"]
                        if col != "Constituency_Type"
                    },
                    "Constituency_Type": (
                        term["Constituency_Type"]
                        if pd.notna(term["Constituency_Type"])
                        else c.Constituency_Type
                    ),
                }
            )
        if problems:
            raise SystemExit(f"{election} by-elections:\n" + "\n".join(problems))
        facts = pd.DataFrame(facts)
        frame = frame.drop(columns=["Constituency_Name", "Constituency_Type"]).merge(
            facts, on=contest, how="left", validate="many_to_one"
        )
        # Poll_No: TCPD's by-elections in the same term come first.
        term_keys = ["State_Name", "Assembly_No", "Constituency_No"]
        prior = (
            theirs[theirs["election"].eq(election)]
            .groupby(term_keys, dropna=False)
            .size()
            .rename("prior")
        )
        order = frame.drop_duplicates(contest)[term_keys + ["Poll_Date", "when"]]
        order = order.sort_values("when")
        order["rank"] = order.groupby(term_keys, dropna=False).cumcount() + 1
        order = order.join(prior, on=term_keys)
        order["Poll_No"] = order["prior"].fillna(0).astype(int) + order["rank"]
        frame = frame.merge(
            order[["State_Name", "Constituency_No", "Poll_Date", "Poll_No"]],
            on=contest,
            how="left",
            validate="many_to_one",
        )
        frame["Election_Type"] = ELECTION_TYPE[election]
        frame = map_parties(frame, parties)
        for col in ["Electors", "Age", "Assembly_No", "Votes"]:
            frame[col] = pd.to_numeric(frame[col], errors="coerce")
        out[election] = derive(frame, CONTEST)
        if out[election].duplicated(CONTEST + ["Position"]).any():
            raise SystemExit(f"{election} by-elections: duplicate positions")
    return out


SUMMARY_LINES = {
    "contested": r"^4\.\s*Contested",
    "electors": r"^4\.\s*Total$",
    "valid": r"^7\.\s*Total\s*Valid Votes Polled",
    "nota": r"^9\.\s*VOTES POLLED FOR 'NOTA'",
}


def constituency_summary(path, seat, sheet=None):
    """Candidates contested, electors, total valid votes and NOTA from one
    seat's page of ECI's report "Constituency Data Summary": a sheet of the
    xlsx, or the seat's block of the PDF ("CONSTITUENCY : 67- Ramgarh")."""
    path = Path(path)
    if path.suffix == ".pdf":
        import pdfplumber

        with pdfplumber.open(path) as pdf:
            text = "\n".join(p.extract_text(layout=True) or "" for p in pdf.pages)
        blocks = re.split(r"CONSTITUENCY\s*:\s*", text)
        block = next(b for b in blocks[1:] if re.match(rf"{seat}\s*-", b))
        lines = [re.split(r"\s{2,}", line.strip()) for line in block.splitlines()]
    else:
        raw = pd.read_excel(path, sheet_name=sheet, header=None, dtype=object)
        lines = [
            [str(c) for c in row if pd.notna(c)] for row in raw.itertuples(index=False)
        ]
    values = {}
    for cells in lines:
        label = cells[0].strip() if cells else ""
        numbers = [c for c in cells[1:] if str(c).replace(".", "").isdigit()]
        for name, pattern in SUMMARY_LINES.items():
            if numbers and name not in values and re.search(pattern, label, re.I):
                values[name] = int(float(numbers[-1]))
    return values


def adjourned_term(tcpd, state, seat, general_year, poll_date):
    """Assembly_No, Year and month for a seat whose poll was adjourned and held
    after a general election, from that election's own rows in TCPD.

    The general election must be the state's latest in TCPD on or before the
    poll (by-election rows, Poll_No above 0, do not count), and TCPD's rows
    for it must lack the seat. Year and month are the general election's, as
    TCPD codes its own adjourned polls (Jayanagar 2018, Vellore 2019).
    """
    label = f"adjourned poll {state} {seat}"
    generals = tcpd[tcpd["State_Name"].eq(state) & tcpd["Poll_No"].eq(0)]
    held = pd.Timestamp(poll_date)
    before = generals[
        generals["Year"] * 100 + generals["month"] <= held.year * 100 + held.month
    ]
    if before.empty or before["Year"].max() != general_year:
        raise SystemExit(
            f"{label}: {general_year} is not {state}'s latest general election "
            f"before {poll_date}"
        )
    rows = generals[generals["Year"].eq(general_year)]
    if rows["Constituency_No"].eq(seat).any():
        raise SystemExit(f"{label}: TCPD already has this seat in {general_year}")
    term = rows[["Assembly_No", "Year", "month"]].drop_duplicates()
    if len(term) != 1:
        raise SystemExit(
            f"{label}: TCPD's {general_year} rows give {len(term)} terms or months"
        )
    return term.iloc[0].to_dict()


def adjourned_table(source, tcpd, parties):
    """Seats whose poll was adjourned and held after a general election TCPD
    has, but which TCPD's rows lack (source.json "adjourned").

    Each is part of that general election: Poll_No 0, with Assembly_No, Year
    and month from the election's own rows (adjourned_term), and the seat's
    facts from its latest TCPD row on the same boundaries (last_election). The
    build stops if the seat's name or reservation differs from TCPD's, or if a
    seat summary disagrees with the rows.
    """
    frames = []
    for item in source.get("adjourned", []):
        state, seat = item["state"], item["seat"]
        label = f"adjourned poll {state} {seat}"
        if "candidates" in item:
            check(item["candidates"])
        frame = READERS[item["format"]](check(item))
        frame = frame[frame["Constituency_No"].eq(seat)].copy()
        if frame.empty:
            raise SystemExit(f"{label}: not in {item['path']}")
        frame["State_Name"] = state
        term = adjourned_term(
            tcpd, state, seat, item["general_year"], item["poll_date"]
        )
        facts = last_election(tcpd, state).loc[seat]
        name = frame["Constituency_Name"].iloc[0]
        if key(facts["Constituency_Name"]) != key(name):
            raise SystemExit(f"{label}: name {name}, TCPD {facts['Constituency_Name']}")
        if (
            "Constituency_Type" in frame
            and frame["Constituency_Type"].ne(facts["Constituency_Type"]).any()
        ):
            raise SystemExit(f"{label}: reservation differs from TCPD")
        for col in SEAT_FACTS + ["Constituency_Name"]:
            frame[col] = facts[col]
        if "summary" in item:
            summary = constituency_summary(
                check(item["summary"]), seat, item["summary"].get("sheet")
            )
            nota = frame["Party_Source"].eq("NOTA")
            found = {
                "contested": int((~nota).sum()),
                "electors": int(frame["Electors"].iloc[0]),
                "valid": int(frame.loc[~nota, "Votes"].sum()),
                "nota": int(frame.loc[nota, "Votes"].sum()),
            }
            if found != summary:
                raise SystemExit(
                    f"{label}: rows give {found}, ECI's seat summary {summary}"
                )
        frame["Assembly_No"], frame["Year"], frame["month"] = (
            term["Assembly_No"],
            term["Year"],
            term["month"],
        )
        frame["Poll_No"] = 0
        frame["Election_Type"] = ELECTION_TYPE[item["election"]]
        frames.append(map_parties(frame, parties))
    table = pd.concat(frames, ignore_index=True)
    for col in ["Electors", "Age", "Assembly_No", "Votes"]:
        table[col] = pd.to_numeric(table.get(col), errors="coerce")
    for col in ["Sex", "Candidate_Type"]:
        if col not in table:
            table[col] = None
    return derive(table, CONTEST)


def facts_before(tcpd, state, seat, general_year):
    """A seat's facts from its latest TCPD general-election row on the
    boundaries of the general election of `general_year` (same DelimID), up to
    and including that year."""
    rows = tcpd[tcpd["State_Name"].eq(state) & tcpd["Poll_No"].eq(0)]
    delim = rows.loc[rows["Year"].eq(general_year), "DelimID"].unique()
    if len(delim) != 1:
        raise SystemExit(f"{state} {general_year}: DelimID {list(delim)}")
    rows = rows[
        rows["DelimID"].eq(delim[0])
        & rows["Year"].le(general_year)
        & rows["Constituency_No"].eq(seat)
    ]
    if rows.empty:
        raise SystemExit(f"{state} {seat}: no TCPD row on {general_year}'s boundaries")
    return rows.sort_values("Year").iloc[-1]


def same_seat(theirs, ours):
    """Seat names agree, allowing ECI's spellings (Dergoan for Dergaon)."""
    a, b = key(theirs), key(ours)
    ratio = difflib.SequenceMatcher(None, a, b).ratio()
    return ratio >= SEAT_NAME_MATCH or a in b or b in a


def missing_tables(source, generals, theirs, parties):
    """Seats missing from TCPD's general elections before 2008 that ECI
    reports (source.json "pre2008"; every listed seat is in data/tcpd_gaps.csv),
    one table per election ("lok_sabha", "assembly").

    ECI's report decides the coding. A seat in the general election's own
    statistical report (the unopposed seats) is Poll_No 0 with the election's
    Assembly_No, Year and month. A seat ECI lists among by-elections (the
    adjourned Assam 1996 and Uttar Pradesh 1996 polls; Shillong, 1983, in ECI's
    annual report) is coded as the by-elections file codes one: the term's
    Assembly_No, Year and month of the poll, and Poll_No after any
    by-election TCPD has for the seat in that term
    (the build stops if TCPD has one, since the order would then need
    checking). Seat facts come from the seat's latest TCPD row on the same
    boundaries; the build stops if the name or reservation differs.
    """
    frames = []
    for item in source.get("pre2008", []):
        state, seat = item["state"], item["seat"]
        label = f"{item['election']} {state} {item['general_year']} seat {seat}"
        tcpd = generals[item["election"]]
        if item["format"] == "eci_transcribed":
            frame = read_eci_transcribed(
                check(item), check(item["transcription"]), item["printed"]
            )
        else:
            frame = READERS[item["format"]](check(item))
        frame = frame[frame["Constituency_No"].eq(seat)].copy()
        if frame.empty:
            raise SystemExit(f"{label}: not in {item['path']}")
        frame["State_Name"] = state
        poll_date = item.get("poll_date")
        if poll_date is None:
            # Unopposed: no poll; check the term against the election's month.
            general = tcpd[
                tcpd["State_Name"].eq(state) & tcpd["Year"].eq(item["general_year"])
            ]
            poll_date = f"{item['general_year']}-{int(general['month'].max()):02d}-01"
        if "Poll_Date" in frame and frame["Poll_Date"].ne(poll_date).any():
            raise SystemExit(f"{label}: source gives {frame['Poll_Date'].iloc[0]}")
        term = adjourned_term(tcpd, state, seat, item["general_year"], poll_date)
        facts = facts_before(tcpd, state, seat, item["general_year"])
        name = frame["Constituency_Name"].iloc[0]
        if not same_seat(facts["Constituency_Name"], name):
            raise SystemExit(f"{label}: name {name}, TCPD {facts['Constituency_Name']}")
        kind = frame["Constituency_Type"].iloc[0]
        # TCPD types Sikkim's Bhutia-Lepcha seats ST until 1999 and BL from 2004.
        if kind != facts["Constituency_Type"] and (
            kind,
            facts["Constituency_Type"],
        ) != (
            "BL",
            "ST",
        ):
            raise SystemExit(f"{label}: type {kind}, TCPD {facts['Constituency_Type']}")
        # TCPD's Lok Sabha file has no District_Name or Sub_Region.
        for col in SEAT_FACTS + ["Constituency_Name"]:
            if col != "Constituency_Type" and col in facts:
                frame[col] = facts[col]
        frame["Assembly_No"] = term["Assembly_No"]
        if item["poll_no"] == 0:
            frame["Year"], frame["month"] = term["Year"], term["month"]
            frame["Poll_No"] = 0
        else:
            held = pd.Timestamp(poll_date)
            prior = theirs[
                theirs["election"].eq(item["election"])
                & theirs["State_Name"].eq(state)
                & theirs["Assembly_No"].eq(term["Assembly_No"])
                & theirs["Constituency_No"].eq(seat)
            ]
            if not prior.empty:
                raise SystemExit(f"{label}: TCPD has by-elections in this term")
            frame["Year"], frame["month"], frame["Poll_No"] = held.year, held.month, 1
        frame["Election_Type"] = ELECTION_TYPE[item["election"]]
        frame["election"] = item["election"]
        frames.append(map_parties(frame, parties))
    table = pd.concat(frames, ignore_index=True)
    # Labels are matched without regard to year; a party PPI first records
    # after the poll is another party (LSP in Uttar Pradesh, 1997, is not the
    # Lok Satta Party of 2006), so the label stays unmatched.
    ppi = pd.read_csv(check(source["reference"]["ppi"]), low_memory=False)
    start = ppi.groupby("Party_ID")["Start_Year"].min()
    later = table["Party_ID"].map(start).gt(table["Year"])
    table.loc[later, "Party"] = table.loc[later, "Party_Source"]
    table.loc[later, ["Party_ID", "Party_Match", "Party_Candidates"]] = [
        None,
        "unmatched",
        0,
    ]
    # Before 2014, label a party as TCPD's rows of that time and state do.
    early = table["Year"].lt(2014) & table["Party_ID"].notna()
    early &= ~table["Party_Match"].isin(["independent", "nota"])
    for i in table.index[early]:
        found = era_label(
            table.at[i, "Party_ID"],
            table.at[i, "State_Name"],
            table.at[i, "Year"],
            parties,
        )
        if found is not None:
            table.at[i, "Party"] = found
    for col in ["Electors", "Age", "Assembly_No", "Votes"]:
        table[col] = pd.to_numeric(table.get(col), errors="coerce")
    for col in ["Sex", "Candidate_Type"]:
        if col not in table:
            table[col] = None
    table = derive(table, CONTEST)
    gaps_gate(source, table, theirs)
    # Shillong has no electors; keep the column whole numbers in both files.
    table["Electors"] = table["Electors"].astype("Int64")
    return {e: t.drop(columns="election") for e, t in table.groupby("election")}


def gaps_gate(source, table, theirs):
    """Stop unless data/tcpd_gaps.csv and the built rows agree: every seat
    marked added is built with that Poll_No and nothing else is; every listed
    seat is missing from TCPD's general election of that year; seats marked
    "in TCPD as a by-election" have a TCPD by-election in the term; and each
    of a seat's sources (several are separated by "; ") is a file in
    MANIFEST.csv."""
    gaps = pd.read_csv(GAPS, dtype={"seat": str})
    listed = set(pd.read_csv(ADJOURNED_RAW / "MANIFEST.csv")["path"])
    tcpd = {
        e: pd.read_csv(check(source["reference"][f]), low_memory=False)
        for e, f in TCPD_FILE.items()
    }
    problems = []
    for g in gaps.itertuples():
        first, _, last = g.seat.partition("-")
        seats = range(int(first), int(last or first) + 1)
        rows = tcpd[g.election]
        rows = rows[rows["State_Name"].eq(g.state) & rows["Poll_No"].eq(0)]
        if rows[rows["Year"].eq(g.year) & rows["Constituency_No"].isin(seats)].shape[0]:
            problems.append(f"{g.state} {g.year} {g.seat}: TCPD has it")
        for path in g.source.split("; "):
            if path not in listed:
                problems.append(f"{g.state} {g.year} {g.seat}: {path} not in MANIFEST")
        if g.outcome == "in TCPD as a by-election":
            term = rows.loc[rows["Year"].eq(g.year), "Assembly_No"].iloc[0]
            found = theirs[
                theirs["election"].eq(g.election)
                & theirs["State_Name"].eq(g.state)
                & theirs["Assembly_No"].eq(term)
                & theirs["Constituency_No"].isin(seats)
            ]
            if found.empty:
                problems.append(f"{g.state} {g.year} {g.seat}: no TCPD by-election")
    listed = set()
    for g in gaps.itertuples():
        first, _, last = g.seat.partition("-")
        listed |= {
            (g.election, g.state, int(g.year), s)
            for s in range(int(first), int(last or first) + 1)
        }
    found = tcpd_gaps(tcpd)
    if listed != found:
        problems.append(
            f"tcpd_gaps.csv lists {sorted(listed - found)} that TCPD has; "
            f"TCPD lacks {sorted(found - listed)} that it does not list"
        )
    problems += added_mismatches(gaps, table)
    if problems:
        raise SystemExit("data/tcpd_gaps.csv:\n" + "\n".join(problems))


# How data/tcpd_gaps.csv's seats are found: every seat number missing between 1
# and the highest number TCPD has for a state's general election before 2008,
# with two adjustments. Assam's 1972 assembly lacks seats 1-3 and 22-30, the
# Mizo and Khasi-Garo hills seats that left Assam when Mizoram and Meghalaya
# were formed in 1972: not missing polls. TCPD's 1980 Lok Sabha rows for Assam
# stop at seat 2 of its 14, so seats 3-14 are not found by the rule but are
# missing.
NOT_GAPS = {("assembly", "Assam", 1972): [1, 2, 3, *range(22, 31)]}
UNSEEN_GAPS = {("lok_sabha", "Assam", 1980): list(range(3, 15))}


def tcpd_gaps(tcpd):
    """Every (election, state, year, seat) TCPD's general elections before
    2008 lack, by the rule above."""
    found = set()
    for election, rows in tcpd.items():
        rows = rows[rows["Poll_No"].eq(0) & rows["Year"].lt(2008)]
        for (state, year), seats in rows.groupby(["State_Name", "Year"]):
            have = set(seats["Constituency_No"].astype(int))
            found |= {
                (election, state, int(year), s)
                for s in range(1, max(have) + 1)
                if s not in have
            }
    for (election, state, year), seats in NOT_GAPS.items():
        found -= {(election, state, year, s) for s in seats}
    for (election, state, year), seats in UNSEEN_GAPS.items():
        found |= {(election, state, year, s) for s in seats}
    return found


def added_mismatches(gaps, table):
    """Seats where the built rows differ from data/tcpd_gaps.csv: a seat marked
    added that is missing, built with another Poll_No, or built with a number
    of rows other than its count of candidates; or a built seat not marked
    added."""
    added = gaps[gaps["outcome"].str.startswith("added")]
    want = {
        (r.election, r.state, int(r.seat), int(r.poll_no)): int(r.candidates)
        for r in added.itertuples()
    }
    keys = ["election", "State_Name", "Constituency_No", "Poll_No"]
    built = {
        (e, s, int(n), int(p)): rows
        for (e, s, n, p), rows in table.groupby(keys).size().items()
    }
    return [
        f"{seat}: tcpd_gaps.csv expects {want.get(seat)} rows, built {built.get(seat)}"
        for seat in sorted(set(want) | set(built))
        if want.get(seat) != built.get(seat)
    ]


def gate(frame, item, tcpd):
    """Stop the build if a seat is missing or the totals disagree."""
    label = f"{item['election']} {item['year']} {item['state']}"
    # Count seat numbers, not names: Bihar has two seats called Kalyanpur.
    seats = frame.groupby("State_Name")["Constituency_No"].nunique()
    if item["election"] == "assembly":
        top = EXPECTED_SEATS.get(item["state"]) or int(
            last_election(tcpd, item["state"]).index.max()
        )
        expected = set(item.get("only_seats") or range(1, top + 1))
        expected -= set(item.get("missing_seats", []))
        found = set(frame["Constituency_No"].astype(int))
        if found != expected:
            raise SystemExit(
                f"{label}: missing seats {sorted(expected - found)}, "
                f"unexpected {sorted(found - expected)}"
            )
    unnumbered = frame["Constituency_No"].isna().sum()
    if unnumbered:
        missing = frame.loc[frame["Constituency_No"].isna(), "Constituency_Name"]
        raise SystemExit(f"{label}: {unnumbered} rows unnumbered: {missing.unique()}")
    if "Source_Valid_Votes" in frame:
        # ECI's "Valid Votes" leaves out NOTA; TCPD's Valid_Votes counts it.
        nota = frame["Votes"].where(frame["Party"].eq("NOTA"), 0)
        contest = [frame[c] for c in CONTEST]
        without_nota = frame["Valid_Votes"] - nota.groupby(contest).transform("sum")
        off = without_nota.ne(frame["Source_Valid_Votes"])
        if off.any():
            bad = frame.loc[off, "Constituency_Name"].unique()
            raise SystemExit(f"{label}: Valid_Votes differs from ECI in {bad}")
    if frame.duplicated(CONTEST + ["Position"]).any():
        raise SystemExit(f"{label}: duplicate positions")
    return f"{label}: {seats.sum()} seats, {len(frame)} rows"


def coverage(tables):
    """Markdown table of elections, seats and candidates for the README."""
    rows = []
    for election, table in tables.items():
        real = table[table["Party"].ne("NOTA")]
        grouped = real.groupby(["State_Name", "Year"])
        summary = grouped.agg(
            seats=("Constituency_No", "nunique"), candidates=("Candidate", "size")
        )
        summary.insert(0, "Election", ELECTION_TYPE[election].split(" (")[0])
        rows.append(summary.reset_index())
    table = pd.concat(rows).rename(columns={"State_Name": "State"})
    lines = [
        "| Election | State | Year | Seats | Candidates |",
        "|---|---|---:|---:|---:|",
    ]
    for r in table.itertuples(index=False):
        state = r.State.replace("_", " ")
        lines.append(
            f"| {r.Election} | {state} | {r.Year} | {r.seats:,} | {r.candidates:,} |"
        )
    return "\n".join(lines)


def update_readme(text, block="coverage"):
    readme = README.read_text()
    start, end = f"<!-- {block}:start -->", f"<!-- {block}:end -->"
    head, rest = readme.split(start)
    _, tail = rest.split(end)
    README.write_text(f"{head}{start}\n{text}\n{end}{tail}")


def unopposed_coding(source):
    """How TCPD codes a contest with one candidate, counted on its pinned
    assembly file (by-elections included): rows in one-candidate contests, how
    many have Votes 0, and how many have the full coding used here for an
    unopposed winner (Votes, Valid_Votes, Turnout_Percentage and Margin 0,
    Deposit_Lost "no")."""
    tcpd = pd.read_csv(check(source["reference"]["tcpd_AE"]), low_memory=False)
    one = tcpd[tcpd["N_Cand"].eq(1)]
    zero = one["Votes"].eq(0)
    full = zero & one["Valid_Votes"].eq(0) & one["Turnout_Percentage"].eq(0)
    full &= one["Margin"].eq(0) & one["Deposit_Lost"].eq("no")
    counts = {"rows": len(one), "votes_0": int(zero.sum()), "coded_so": int(full.sum())}
    pd.DataFrame([counts]).to_csv(UNOPPOSED_OUT, index=False)
    return (
        f"Of the {counts['rows']:,} rows in one-candidate contests in TCPD's "
        f"assembly file, {counts['votes_0']:,} have `Votes` 0 and "
        f"{counts['coded_so']:,} are coded exactly this way."
    )


def main():
    source = json.loads(SOURCE.read_text())
    ref = source["reference"]
    tcpd = {e: read_tcpd(ref[f]) for e, f in TCPD_FILE.items()}
    parties = load_parties(source, tcpd)
    numbers = check(ref["ls_2024_numbers"])
    frames = {e: [] for e in OUTPUT}
    for item in source["results"]:
        frame = build_election(item, tcpd[item["election"]], parties, numbers)
        print(gate(frame, item, tcpd[item["election"]]))
        frames[item["election"]].append(frame)

    RELEASE.mkdir(parents=True, exist_ok=True)
    manifest = {"files": {}}
    unmatched = []
    tables = {e: pd.concat(frames[e], ignore_index=True) for e in OUTPUT}
    cards, by_rows = byelections.read_cards(source)
    generals = {e: pd.concat([tcpd[e], tables[e]], ignore_index=True) for e in OUTPUT}
    theirs = byelections.tcpd_byelections(source)
    by_tables = byelection_tables(by_rows, generals, theirs, parties)
    outputs = [(e, OUTPUT[e], tables[e]) for e in OUTPUT]
    outputs += [(e, BY_OUTPUT[e], by_tables[e]) for e in BY_OUTPUT]
    adjourned = adjourned_table(source, tcpd["assembly"], parties)
    outputs += [("assembly", ADJOURNED_OUTPUT, adjourned)]
    missing = missing_tables(source, tcpd, theirs, parties)
    outputs += [(e, MISSING_OUTPUT[e], missing[e]) for e in MISSING_OUTPUT]
    for election, name, table in outputs:
        named = table["Party"].ne("IND") & table["Party"].ne("NOTA")
        unmatched.append(
            table[named & table["Party_ID"].isna()]
            .groupby(["State_Name", "Year", "Party"])
            .size()
            .rename("candidates")
            .reset_index()
            .assign(election=election)
        )
        table = table.reindex(columns=tcpd[election].columns)
        # TCPD writes these as integers; a column that held a blank while being
        # built would otherwise be written as 1983.0.
        for col in INTEGER_COLUMNS:
            whole = pd.to_numeric(table[col], errors="raise")
            if (whole.dropna() % 1).ne(0).any():
                raise SystemExit(f"{name}: {col} has a fraction")
            table[col] = whole.astype("Int64")
        path = RELEASE / name
        table.to_csv(path, index=False, compression=GZIP)
        manifest["files"][str(path)] = {
            "rows": len(table),
            "contests": int(table.groupby(CONTEST, dropna=False).ngroups),
            "sha256": sha256(path),
            "filled_share": table.notna().mean().round(4).to_dict(),
        }
    cards.to_csv(byelections.CARDS_OUT, index=False)
    manifest["files"][str(byelections.CARDS_OUT)] = {
        "rows": len(cards),
        "sha256": sha256(byelections.CARDS_OUT),
    }
    audit = (
        pd.concat([*tables.values(), *by_tables.values(), adjourned, *missing.values()])
        .query("Party_Match not in ['independent', 'nota']")
        .groupby(
            [
                "Party_Source",
                "State_Name",
                "Party",
                "Party_ID",
                "Party_Match",
                "Party_Candidates",
            ],
            dropna=False,
        )
        .size()
        .rename("candidates")
        .reset_index()
        .sort_values(
            ["candidates", "Party_Source", "State_Name"], ascending=[False, True, True]
        )
    )
    audit_out = RELEASE / "party_matches.csv"
    audit.to_csv(audit_out, index=False)
    manifest["files"][str(audit_out)] = {"sha256": sha256(audit_out)}
    parties_out = RELEASE / "parties_not_in_ppi.csv"
    pd.concat(unmatched).sort_values(
        ["candidates", "State_Name", "Year", "Party", "election"],
        ascending=[False, True, True, True, True],
    ).to_csv(parties_out, index=False)
    manifest["files"][str(parties_out)] = {"sha256": sha256(parties_out)}
    unopposed = unopposed_coding(source)
    manifest["files"][str(UNOPPOSED_OUT)] = {"sha256": sha256(UNOPPOSED_OUT)}
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n")
    update_readme(coverage(tables))
    update_readme(unopposed, "unopposed")
    print(f"wrote {', '.join(manifest['files'])}")


if __name__ == "__main__":
    main()
