import pprint
import requests
from bs4 import BeautifulSoup
import json
import os
import gc
import pandas as pd
from datetime import datetime
import datetime as dt
import re
import logging
import psycopg2
from dotenv import load_dotenv
from tqdm import tqdm
from psycopg2 import OperationalError
from concurrent.futures import ThreadPoolExecutor
from psycopg2 import pool
import multiprocessing
multiprocessing.set_start_method("fork", force=True)
from functools import partial
import traceback
import gc
import csv
from single_case_lookup import cnr_number
import itertools
import time
import random
from concurrent.futures import ThreadPoolExecutor, as_completed

timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")

load_dotenv()

os.makedirs("logs", exist_ok=True)
logging.basicConfig(
    filename="logs/get_view_business_logs.log", level=logging.INFO
)

csv_path = f"{cnr_number}.csv"

def get_next_date(next_hearing_date): #this function modifies the next hearing date to prepare it for api_response
    next_hearing = next_hearing_date
    next_date = next_hearing.replace("-", "")
    next_date_list = list(next_date)
    next_day = "".join(next_date_list[:2]) #+ next_date_list[1]
    next_month = "".join(next_date_list[2:4]) #+ next_date_list[3]
    next_year = "".join(next_date_list[4:8]) #+ next_date_list[5] + next_date_list[6] + next_date_list[7]
    nextdate1 = next_year + next_month + next_day
    return nextdate1

def national_courtcode(cnr_number): #This function extracts first six elements of cnr to make the national court code
    cnr_elements = list(cnr_number)
    national_court_code = "".join(cnr_elements[:6])
    return national_court_code

def process_case(row):
    """
    Function to process a single court case (API call + parsing).
    Runs in parallel for multiple cases at once.
    """
    cnr_number = row.get('cnr_number')
    next_hearing = row.get('next_hearing_date')
    next_hearing_date = get_next_date(next_hearing)
    hearing_date = row.get('business_on_date')
    national_court_code = national_courtcode(cnr_number)
    
    headers = {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8'}
    data = [
        ('nextdate1', next_hearing_date),
        ('case_number1', cnr_number),
        ('disposal_flag', 'Pending'),
        ('businessDate', hearing_date),
        ('national_court_code', national_court_code),
        ('court_no', '2'),
        # ('search_by', 'CScaseType'),
        # ('srno', '134'),
        ('ajax_req', 'true'),
    ]

    try:
        response = requests.post(
            'https://services.ecourts.gov.in/ecourtindia_v6/?p=home/viewBusiness',
            headers=headers,
            data=data
        )
        
        sleepy_time = random.uniform(0.75, 3.25)
        time.sleep(sleepy_time) 

        if response.status_code == 200:
            row['business_html'] = response.text
            # print(response.text) #DO NOT PANIC. UNCOMMENT THIS IF SOMETHING BREAKS.
            json_data = json.loads(response.text)
            to_parse = json_data['data_list']
            
            if to_parse:
                doc = BeautifulSoup(to_parse, "html.parser")
                table = doc.find("table")
                if table:
                    trs = table.find_all("tr")
                    for tr in trs:
                        first_td_text = tr.find('td').get_text()
                        if re.search(r'\bbusiness\b', first_td_text, re.IGNORECASE):
                            business_text = " ".join(tr.find_all("td")[2].get_text(strip=True).split(" "))
                            if business_text == "":
                                row['business_text'] = "E018: No hearing details found"
                                logging.error(f"hearing details not found for cnr_number {cnr_number} on {hearing_date}")
                            else:
                                row['business_text'] = business_text
                                break
                else:
                    row['business_text'] = "E018: No hearing details found"
                    logging.error(f"business table not found for cnr_number {cnr_number} on {hearing_date}")
            else:
                row['business_text'] = "E018: No hearing details found"
                logging.error(f"data list not found for cnr_number {cnr_number} on {hearing_date}")
        else:
            row['business_html'] = response.status_code
            row['business_text'] = "E018: No hearing details found"
            logging.error(f"API call failed for cnr_number {cnr_number} with status code {response.status_code}")

    except Exception as e:
        row['business_text'] = "E018: No hearing details found (Exception)"
        logging.error(f"API call failed for cnr_number {cnr_number} with status code {response.status_code}: {e}")
    
    return row

def update_csv_with_api_data_parallel(csv_path, output_csv, num_threads=10):
    """
    Uses ThreadPoolExecutor to process multiple cases in parallel.
    """
    updated_rows = []
    
    with open(csv_path, mode="r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames)
        if 'business_html' not in fieldnames:
            fieldnames.append('business_html')
        if 'business_text' not in fieldnames:
            fieldnames.append('business_text')
        
        rows = list(reader)

        # Parallel processing using ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=num_threads) as executor:
        # Create an empty dictionary to store future tasks
        future_to_row = {}

        # Submit each row to be processed in parallel
        for row in tqdm(rows, desc="processing business response"):
            future = executor.submit(process_case, row)  # Start processing row in background
            future_to_row[future] = row  # Store future as key and original row as value

        # Collect results as tasks complete
        for future in as_completed(future_to_row):
            result = future.result()  # Get processed row
            updated_rows.append(result)  # Add to updated list

    
    with open(output_csv, mode="w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(updated_rows)
    
    print(f"Updated CSV with new columns 'business_html' and 'business_text' at: {output_csv}")

output_csv = f"{cnr_number}_details_{timestamp}.csv"
update_csv_with_api_data_parallel(csv_path, output_csv)