from pathlib import Path

import pandas as pd
import pytest

from eci_results.build import facts_before, same_seat
from eci_results.sources import read_eci_bye_page, read_eci_uncontested

RAW = Path("data/raw/eci_reports/adjourned")


@pytest.mark.skipif(not RAW.exists(), reason="raw reports not present")
def test_bye_page_rows_add_up_to_its_valid_votes():
    frame = read_eci_bye_page(RAW / "eci_bye_1996_11/LA_AS_52.htm")
    assert frame["Votes"].sum() == 84551
    assert len(frame) == 5
    assert set(frame["Poll_Date"]) == {"1996-10-11"}
    assert set(frame["Electors"]) == {161769}
    # The page leaves Sex blank for four candidates; it stays blank.
    assert frame["Sex"].isna().sum() == 4


@pytest.mark.skipif(not RAW.exists(), reason="raw reports not present")
def test_bye_page_without_total_row_checks_against_valid_votes():
    frame = read_eci_bye_page(RAW / "eci_bye_1997_02/UP-385-LA.html")
    assert frame["State_Name"].iloc[0] == "Uttar_Pradesh"
    assert frame["Constituency_Type"].iloc[0] == "SC"
    assert frame["Votes"].sum() == 92714


@pytest.mark.skipif(not RAW.exists(), reason="raw reports not present")
def test_uncontested_seats_are_those_with_one_contestant():
    frame = read_eci_uncontested(RAW / "arunachal_pradesh_1999/Statistical_Report.pdf")
    assert frame["Constituency_No"].tolist() == [2, 41, 43, 55]
    anini = frame[frame["Constituency_No"].eq(41)].iloc[0]
    assert (anini["Candidate"], anini["Party_Source"]) == ("RAJESH TACHO", "INC")
    assert (anini["Electors"], anini["Votes"]) == (3710, 0)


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


GAPS = Path("data/tcpd_gaps.csv")
RELEASE = Path("data/release")


@pytest.mark.skipif(not RAW.exists(), reason="raw reports not present")
def test_shillong_transcription_matches_the_printed_totals():
    from eci_results.sources import read_eci_transcribed

    folder = RAW / "eci_annual_report_1983"
    printed = {"pdf_page": 113, "seat": 1, "name": "SHILLONG", "type": "GEN",
               "valid": 299206, "rejected": 12753, "polled": 311959}  # fmt: skip
    frame = read_eci_transcribed(
        folder / "First_Annual_Report_1983.pdf", folder / "shillong_1983.csv", printed
    )
    assert len(frame) == 6
    assert frame["Votes"].sum() == 299206
    assert frame["Votes"].max() == 87351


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


@pytest.mark.skipif(not RELEASE.exists(), reason="release files not built")
def test_every_added_seat_is_built_and_nothing_else():
    gaps = pd.read_csv(GAPS, dtype={"seat": str})
    added = gaps[gaps["outcome"].str.startswith("added")]
    want = {(r.state, int(r.seat), int(r.poll_no)) for r in added.itertuples()}
    built = set()
    for name in ["AE_missing_before_2008.csv.gz", "GE_missing_before_2008.csv.gz"]:
        rows = pd.read_csv(RELEASE / name)
        built |= set(zip(rows["State_Name"], rows["Constituency_No"], rows["Poll_No"]))
    assert want == built
