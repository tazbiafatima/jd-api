"""
Case Lookup Service
Fetches complete case history and business details from eCourts India
"""

import requests
from bs4 import BeautifulSoup
import json
import re
import datetime as dt
import time
import random
import logging
from typing import List, Dict, Optional
from concurrent.futures import ThreadPoolExecutor, as_completed

logger = logging.getLogger(__name__)


def single_case_lookup(cnr_number: str) -> Optional[str]:
    """
    Fetch case history HTML from eCourts API

    Args:
        cnr_number: Case Number Reference

    Returns:
        HTML response text or None if failed
    """
    url = "https://services.ecourts.gov.in/ecourtindia_v6/?p=home/viewHistory"

    headers = {
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    }

    data = {
        "cino": cnr_number,
        "ajax_req": "true",
    }

    try:
        response = requests.post(url, headers=headers, data=data, timeout=30)

        if response.status_code == 200:
            return response.text
        else:
            logger.error(
                f"Failed to fetch history for {cnr_number}. Status: {response.status_code}"
            )
            return None
    except Exception as e:
        logger.error(f"Exception fetching history for {cnr_number}: {e}")
        return None


def parse_response_text(response_text: str, cnr_number: str) -> List[Dict]:
    """
    Parse case history HTML into structured hearing data

    Args:
        response_text: HTML response from API
        cnr_number: Case Number Reference

    Returns:
        List of hearing dictionaries
    """
    if not response_text:
        logger.warning(f"No response text for {cnr_number}")
        return []

    try:
        data = json.loads(response_text)
        soup = BeautifulSoup(data["data_list"], "html.parser")
    except Exception as e:
        logger.error(f"Failed to parse JSON/HTML for {cnr_number}: {e}")
        return []

    parsed_hearings = []

    # Extract first hearing date
    first_hearing_date = None
    status_table = soup.find("table", class_="case_status_table")
    if status_table:
        rows_ = status_table.find_all("tr")
        if rows_:
            cols = rows_[0].find_all("td")
            if len(cols) >= 2:
                first_hearing_date = (
                    cols[1].text.strip() or "E015: No first hearing date found"
                )

    # Extract all acts and sections
    acts_table = soup.find("table", id="act_table")
    all_acts = []
    if acts_table:
        for r in acts_table.find_all("tr")[1:]:
            columns = r.find_all("td")
            if len(columns) == 2:
                act = columns[0].text.strip()
                sections = columns[1].text.strip().split(",")
                all_acts.append({"act_name": act, "sections": sections})
    else:
        all_acts = [
            {"act_name": "E013: No acts found", "sections": ["E016: No sections found"]}
        ]

    # Extract hearing history
    history_tables = soup.find_all("table", {"class": ["history_table", "table"]})

    for table in history_tables:
        thead = table.find("thead")
        if not thead:
            continue

        th_cols = thead.find_all("td")
        if len(th_cols) == 4 and re.search(
            r"\bjudge\b", th_cols[0].get_text(), flags=re.IGNORECASE
        ):
            history_body = table.find("tbody")
            if not history_body:
                continue

            rows_ = history_body.find_all("tr")
            for i, row_ in enumerate(rows_, start=1):
                cols = row_.find_all("td")
                if len(cols) == 4:
                    hearing_data = {
                        "number_of_hearing": i,
                        "cnr_number": cnr_number,
                        "first_hearing_date": first_hearing_date,
                        "judge": cols[0].text.strip() or "E012: Judge name not found",
                        "business_on_date": cols[1].text.strip(),
                        "next_hearing_date": cols[2].text.strip()
                        or "E014: Next hearing date not found",
                        "purpose": cols[3].text.strip() or "E017: No purpose found",
                        "all_acts_and_sections": json.dumps(all_acts),
                        "date_processed": dt.datetime.now().strftime(
                            "%Y-%m-%d %H:%M %p"
                        ),
                    }
                    parsed_hearings.append(hearing_data)

    return parsed_hearings


def get_next_date(next_hearing_date: str) -> str:
    """Format next hearing date for API (DD-MM-YYYY -> YYYYMMDD)"""
    next_date = next_hearing_date.replace("-", "")
    next_date_list = list(next_date)
    next_day = "".join(next_date_list[:2])
    next_month = "".join(next_date_list[2:4])
    next_year = "".join(next_date_list[4:8])
    return next_year + next_month + next_day


def national_courtcode(cnr_number: str) -> str:
    """Extract national court code from CNR (first 6 characters)"""
    return cnr_number[:6]


def fetch_business_details(hearing: Dict, disposal_flag: str = "Pending") -> Dict:
    """
    Fetch business details for a single hearing

    Args:
        hearing: Hearing data dictionary
        disposal_flag: "Pending" or "DisposedP"

    Returns:
        Updated hearing dict with business_text
    """
    cnr_number = hearing.get("cnr_number")
    next_hearing = hearing.get("next_hearing_date")
    hearing_date = hearing.get("business_on_date")

    # Skip if error codes present
    if next_hearing.startswith("E0") or not next_hearing:
        hearing["business_text"] = "E018: No hearing details found (invalid next date)"
        return hearing

    try:
        next_hearing_date = get_next_date(next_hearing)
        national_court_code = national_courtcode(cnr_number)
    except:
        hearing["business_text"] = "E018: No hearing details found (date format error)"
        return hearing

    headers = {"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"}
    data = [
        ("nextdate1", next_hearing_date),
        ("case_number1", cnr_number),
        ("disposal_flag", disposal_flag),
        ("businessDate", hearing_date),
        ("national_court_code", national_court_code),
        ("court_no", "2"),
        ("ajax_req", "true"),
    ]

    try:
        response = requests.post(
            "https://services.ecourts.gov.in/ecourtindia_v6/?p=home/viewBusiness",
            headers=headers,
            data=data,
            timeout=30,
        )

        # Add delay to avoid rate limiting
        time.sleep(random.uniform(0.75, 1.5))

        if response.status_code == 200:
            json_data = json.loads(response.text)
            to_parse = json_data.get("data_list")

            if to_parse:
                doc = BeautifulSoup(to_parse, "html.parser")
                table = doc.find("table")
                if table:
                    trs = table.find_all("tr")
                    for tr in trs:
                        first_td = tr.find("td")
                        if first_td and re.search(
                            r"\bbusiness\b", first_td.get_text(), re.IGNORECASE
                        ):
                            business_text = " ".join(
                                tr.find_all("td")[2].get_text(strip=True).split(" ")
                            )
                            if business_text:
                                hearing["business_text"] = business_text
                                hearing["date_processed"] = dt.datetime.now().strftime(
                                    "%Y-%m-%d %H:%M %p"
                                )
                                return hearing

            hearing["business_text"] = "E018: No hearing details found"
        else:
            hearing["business_text"] = "E018: No hearing details found"
            logger.error(
                f"Business API failed for {cnr_number} with status {response.status_code}"
            )

    except Exception as e:
        hearing["business_text"] = "E018: No hearing details found (Exception)"
        logger.error(f"Exception fetching business for {cnr_number}: {e}")

    # Update date_processed to reflect when business details were fetched
    hearing["date_processed"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M %p")
    return hearing


def get_complete_case_data(cnr_number: str, num_threads: int = 5) -> List[Dict]:
    """
    Fetch complete case data including all hearings and business details

    Args:
        cnr_number: Case Number Reference
        num_threads: Number of parallel threads for business details

    Returns:
        List of complete hearing records
    """
    logger.info(f"Starting case lookup for {cnr_number}")

    # Step 1: Fetch case history
    response_text = single_case_lookup(cnr_number)
    if not response_text:
        logger.error(f"Failed to fetch case history for {cnr_number}")
        return []

    # Step 2: Parse hearings
    hearings = parse_response_text(response_text, cnr_number)
    if not hearings:
        logger.warning(f"No hearings found for {cnr_number}")
        return []

    logger.info(
        f"Found {len(hearings)} hearings for {cnr_number}, fetching business details..."
    )

    # Step 3: Fetch business details in parallel
    updated_hearings = []
    with ThreadPoolExecutor(max_workers=num_threads) as executor:
        future_to_hearing = {}
        for hearing in hearings:
            future = executor.submit(fetch_business_details, hearing)
            future_to_hearing[future] = hearing

        for future in as_completed(future_to_hearing):
            result = future.result()
            updated_hearings.append(result)

    # Sort by hearing number
    updated_hearings.sort(key=lambda x: x.get("number_of_hearing", 0))

    logger.info(
        f"Completed case lookup for {cnr_number}: {len(updated_hearings)} hearings with details"
    )
    return updated_hearings
