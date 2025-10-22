import requests
import os
import gc
import pandas as pd
from bs4 import BeautifulSoup
from datetime import datetime
import datetime as dt
import json
import re
import time

timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
# 'MHCC020159052016'

cnr_number = input("Enter CNR number: ").strip()
csv_name = f"{cnr_number}"


def single_case_lookup(cnr_number):
        #Define URL
    url = 'https://services.ecourts.gov.in/ecourtindia_v6/?p=home/viewHistory'

    headers = {
            'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
        }

        # Define the data (parameters)
    data = { 
                #'court_code': 5, 
                # 'state_code': state_code, 
                # 'dist_code': district_code, 
                # 'court_complex_code': court_code, 
                # 'est_code': establishment_code,
                #'case_no': '201600055402023',
                'cino': cnr_number, 
                #'hideparty': '', 
                #'search_flag': 'CScaseNumber', 
                #'search_by': 'CSact', 
                'ajax_req': 'true',
                #'app_token': 'ceff78e7e99e17c4e029d604f10a92dc571be45f4638d1475ada201889f83ffd' 
                }

            # Send the POST request
    response = requests.post(
            url,
            #cookies=cookies,
            headers=headers,
            data=data,
            )
    if response.status_code == 200:
        return response.text

    else:
        print(f"ERROR! No history_html for {cnr_number} found. Error {response.status_code}")
        return 

def parsing_response_text(response_text):
    
    if not response_text:
        print("Sorry, no updates here")
    else:
        data = json.loads(response_text)
        soup = BeautifulSoup(data["data_list"], "html.parser")

        # Return a list of hearing dictionaries. One list for one row. This function will only parse one case at a time.
        parsed_hearings = []

        # Example snippet
        first_hearing_date = None
        status_table = soup.find("table", class_="case_status_table")
        if status_table:
            rows_ = status_table.find_all("tr")
            cols = rows_[0].find_all("td")
            if len(cols) >= 2:
                first_hearing_date = (
                    cols[1].text.strip() or "E015: No first hearing date found"
                )

        # All acts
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
                {
                    "act_name": "E013: No acts found",
                    "sections": "E016: No sections found as no acts found",
                }
            ]

            # log.error("No acts table found in the case history html")

        # History table
        history_tables = soup.find_all("table", {"class": ["history_table", "table"]})

        # For each table, check if it’s the correct one:
        for table in history_tables:
            thead = table.find("thead")
            if not thead:
                continue

            th_cols = thead.find_all("td")
            # If has 4 columns and the first column is something like 'Judge...'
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
                        judge_name = cols[0].text.strip() or "E012: Judge name not found."
                        next_hearing_date = (
                            cols[2].text.strip() or "E014: Next hearing date not found"
                        )
                        hearing_data = {
                            "number_of_hearing": i,
                            "cnr_number": cnr_number,
                            "first_hearing_date": first_hearing_date,
                            "next_hearing_date": next_hearing_date,
                            "judge": judge_name,
                            "business_on_date": cols[1].text.strip(),
                            "purpose": cols[3].text.strip() or "E017: No purpose found",
                            # Possibly more fields from the original row
                            # "state_code": row[2],
                            # "district_code": row[3],
                            # "est_code": row[5] or "E009: No establishment code found",
                            # "court_code": row[4],
                            # "act_code": row[6],
                            # "section_number": row[7],
                            # Convert acts to JSON outside, or store them as a Python object:
                            "all_acts_and_sections": all_acts,
                            # Timestamps
                            # "date_scraped": row[1],
                            "date_processed": dt.datetime.now().strftime(
                                "%Y-%m-%d %H:%M %p"
                            ),
                        }
                        parsed_hearings.append(hearing_data)

    return parsed_hearings

def main():
    response_text = single_case_lookup(cnr_number)
    hearings = parsing_response_text(response_text)
    df = pd.DataFrame(hearings).to_csv(f"{csv_name}.csv", index=False)

main()