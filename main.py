from fastapi import FastAPI, HTTPException, Depends, Header, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
import psycopg2
from psycopg2.extras import RealDictCursor
import os
import csv
import logging
from pathlib import Path
from dotenv import load_dotenv
from case_lookup_service import get_complete_case_data

load_dotenv()

app = FastAPI()

# CORS Configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # In production, specify your frontend URL
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# API Key from environment
API_KEY = os.getenv("API_KEY")
# Load all environment variables into variables
API_KEY = os.getenv("API_KEY")
DB_HOST = os.getenv("DB_HOST")
DB_PORT = os.getenv("DB_PORT")
DB_NAME = os.getenv("DB_NAME")
DB_USER = os.getenv("DB_USER")
DB_PASSWORD = os.getenv("DB_PASSWORD")


# Database connection pool
from psycopg2 import pool
import atexit

connection_pool = None


def init_connection_pool():
    global connection_pool
    connection_pool = pool.ThreadedConnectionPool(
        1,  # minimum connections
        20,  # maximum connections
        host=DB_HOST,
        port=DB_PORT,
        database=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD,
        sslmode="require",
    )


def get_db_connection():
    if connection_pool is None:
        init_connection_pool()
    conn = connection_pool.getconn()
    conn.cursor_factory = RealDictCursor
    return conn


def return_connection(conn):
    if connection_pool:
        connection_pool.putconn(conn)


# Clean up pool on exit
def close_pool():
    if connection_pool:
        connection_pool.closeall()


atexit.register(close_pool)


if not API_KEY:
    raise ValueError("API_KEY not found in .env file")
if not all([DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD]):
    raise ValueError("Database configuration incomplete in .env file")


# Dependency: Verify API Key
def verify_api_key(x_api_key: str = Header()):
    if x_api_key != API_KEY:
        raise HTTPException(status_code=403, detail="Invalid API key")
    return x_api_key


# ============================================
# PUBLIC ENDPOINT (No authentication)
# ============================================


@app.get("/")
def read_root():
    return {"message": "API is running!"}


# ============================================
# PROTECTED ENDPOINTS (Require API Key)
# ============================================


@app.get("/api/case_age", dependencies=[Depends(verify_api_key)])
def get_items():
    """Get all items - requires API key"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT count(distinct cnr_number) FROM age_by_cnr")
        items = cur.fetchall()
        cur.close()
        return_connection(conn)
        return items
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.get("/api/districts", dependencies=[Depends(verify_api_key)])
def get_all_districts():
    """Get list of all state-district combinations"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(
            """
            SELECT 
                state_code,
                district_code,
                COUNT(*) as case_count
            FROM age_by_cnr
            GROUP BY state_code, district_code
            ORDER BY state_code, district_code
        """
        )
        districts = cur.fetchall()
        cur.close()
        return_connection(conn)
        return districts
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.get("/api/items/{cnr_number}", dependencies=[Depends(verify_api_key)])
def get_item(cnr_number: str):
    """Get single item by ID - requires API key"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(
            "SELECT * FROM case_history_murder WHERE cnr_number = %s", (cnr_number,)
        )
        item = cur.fetchall()
        cur.close()
        return_connection(conn)

        if item is None:
            raise HTTPException(status_code=404, detail="Item not found")
        return item
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.get("/api/items/state/{state_code}", dependencies=[Depends(verify_api_key)])
def get_item(state_code: str):
    """Get single item by ID - requires API key"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(
            "SELECT * FROM case_history_murder WHERE state_code = %s", (state_code,)
        )
        item = cur.fetchall()
        cur.close()
        return_connection(conn)

        if item is None:
            raise HTTPException(status_code=404, detail="Item not found")
        return item
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.get(
    "/api/state-district/{state_code}/{district_code}",
    dependencies=[Depends(verify_api_key)],
)
def get_item(state_code: str, district_code: str):
    """Get single item by ID - requires API key"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(
            "SELECT * FROM case_history_murder WHERE state_code = %s AND district_code = %s",
            (
                state_code,
                district_code,
            ),
        )
        item = cur.fetchall()
        cur.close()
        return_connection(conn)

        if item is None:
            raise HTTPException(status_code=404, detail="Item not found")
        return item
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.get(
    "/api/state-district/{state_code}/{district_code}/stats/sexual-assault",
    dependencies=[Depends(verify_api_key)],
)
def get_district_stats_sa(state_code: str, district_code: str):
    """Get statistics for Sexual Assault cases in a district (excluding cases also in murder)"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()

        # Get state and district names
        cur.execute(
            """
            SELECT 
                s.state_name,
                d.district_name
            FROM states s
            LEFT JOIN districts d 
                ON d.state_code = s.state_code 
                AND d.district_code = %s
            WHERE s.state_code = %s
            LIMIT 1
        """,
            (district_code, state_code),
        )
        names_result = cur.fetchone()
        state_name = (
            names_result["state_name"] if names_result else f"State {state_code}"
        )
        district_name = (
            names_result["district_name"]
            if names_result
            else f"District {district_code}"
        )

        # Get age data from age_by_cnr_sa_2025 table
        # Exclude invalid ages: -143, -65, -22, 0
        cur.execute(
            """
            SELECT 
                cnr_number,
                case_age_days
            FROM age_by_cnr_sa_2025
            WHERE state_code = %s 
              AND district_code = %s
              AND case_age_days IS NOT NULL
              AND case_age_days NOT IN (-143, -65, -22, 0)
              AND case_age_days > 0
              AND cnr_number <> ''
              AND cnr_number NOT LIKE 'E%%'
              AND cnr_number NOT ILIKE '%%No CNR%%'
              AND cnr_number NOT ILIKE '%%No Records%%'
            ORDER BY case_age_days
        """,
            (state_code, district_code),
        )
        case_data = cur.fetchall()

        # Get total pending cases (excluding CNRs also in murder table)
        cur.execute(
            """
            SELECT COUNT(DISTINCT cnr_number) as total_pending
            FROM cnr_sa_sep_2025_pending sa
            WHERE sa.state_code = %s AND sa.district_code = %s
              AND sa.cnr_number <> ''
              AND sa.cnr_number NOT LIKE 'E0%%'
              AND sa.cnr_number NOT ILIKE '%%No CNR%%'
              AND sa.cnr_number NOT ILIKE '%%No Records%%'
              AND NOT EXISTS (
                SELECT 1
                FROM cnr_murder_sep_2025_pending m
                WHERE m.cnr_number = sa.cnr_number
                  AND m.cnr_number <> ''
                  AND m.cnr_number NOT LIKE 'E0%%'
                  AND m.cnr_number NOT ILIKE '%%No CNR%%'
                  AND m.cnr_number NOT ILIKE '%%No Records%%'
              )
        """,
            (state_code, district_code),
        )
        total_pending_result = cur.fetchone()
        total_pending = (
            total_pending_result["total_pending"] if total_pending_result else 0
        )

        # Calculate age statistics
        if case_data and len(case_data) > 0:
            ages = [item["case_age_days"] for item in case_data]
            avg_age = sum(ages) / len(ages)
            ages_sorted = sorted(ages)
            median_age = ages_sorted[len(ages_sorted) // 2]

            summary = {
                "total_cases": total_pending,
                "avg_age": avg_age,
                "min_age": min(ages),
                "max_age": max(ages),
                "median_age": median_age,
            }
            has_age_data = True
        else:
            summary = {
                "total_cases": total_pending,
            }
            has_age_data = False

        cur.close()
        return_connection(conn)

        return {
            "state_code": state_code,
            "district_code": district_code,
            "state_name": state_name,
            "district_name": district_name,
            "case_type": "Sexual Assault (IPC 376)",
            "case_data": case_data if has_age_data else [],
            "summary": summary,
            "has_age_data": has_age_data,
            "has_disposal_data": False,
            "total_cases": total_pending,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.get(
    "/api/state-district/{state_code}/{district_code}/stats/attempted-murder",
    dependencies=[Depends(verify_api_key)],
)
def get_district_stats_am(state_code: str, district_code: str):
    """Get statistics for Attempted Murder cases in a district"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()

        # Get state and district names
        cur.execute(
            """
            SELECT 
                s.state_name,
                d.district_name
            FROM states s
            LEFT JOIN districts d 
                ON d.state_code = s.state_code 
                AND d.district_code = %s
            WHERE s.state_code = %s
            LIMIT 1
        """,
            (district_code, state_code),
        )
        names_result = cur.fetchone()
        state_name = (
            names_result["state_name"] if names_result else f"State {state_code}"
        )
        district_name = (
            names_result["district_name"]
            if names_result
            else f"District {district_code}"
        )

        # Get total pending cases (excluding cases also in murder or sexual assault)
        cur.execute(
            """
            SELECT COUNT(DISTINCT cnr_number) as total_pending
            FROM cnr_attempted_murder_sep_2025_pending am
            WHERE am.state_code = %s AND am.district_code = %s
              AND am.cnr_number <> ''
              AND am.cnr_number NOT LIKE 'E0%%'
              AND am.cnr_number NOT ILIKE '%%No CNR%%'
              AND am.cnr_number NOT ILIKE '%%No Records%%'
              AND NOT EXISTS (
                SELECT 1
                FROM cnr_murder_sep_2025_pending m
                WHERE m.cnr_number = am.cnr_number
                  AND m.cnr_number <> ''
                  AND m.cnr_number NOT LIKE 'E0%%'
                  AND m.cnr_number NOT ILIKE '%%No CNR%%'
                  AND m.cnr_number NOT ILIKE '%%No Records%%'
              )
              AND NOT EXISTS (
                SELECT 1
                FROM cnr_sa_sep_2025_pending sa
                WHERE sa.cnr_number = am.cnr_number
                  AND sa.cnr_number <> ''
                  AND sa.cnr_number NOT LIKE 'E0%%'
                  AND sa.cnr_number NOT ILIKE '%%No CNR%%'
                  AND sa.cnr_number NOT ILIKE '%%No Records%%'
              )
        """,
            (state_code, district_code),
        )
        total_pending_result = cur.fetchone()
        total_pending = (
            total_pending_result["total_pending"] if total_pending_result else 0
        )

        cur.close()
        return_connection(conn)

        return {
            "state_code": state_code,
            "district_code": district_code,
            "state_name": state_name,
            "district_name": district_name,
            "case_type": "Attempted Murder (IPC 307)",
            "total_cases": total_pending,
            "has_age_data": False,
            "has_disposal_data": False,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.get(
    "/api/state-district/{state_code}/{district_code}/stats",
    dependencies=[Depends(verify_api_key)],
)
def get_district_stats(state_code: str, district_code: str):
    """Get statistics for a specific state-district combination with linked beeswarm data"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()

        # Get state and district names
        cur.execute(
            """
            SELECT 
                s.state_name,
                d.district_name
            FROM states s
            LEFT JOIN districts d 
                ON d.state_code = s.state_code 
                AND d.district_code = %s
            WHERE s.state_code = %s
            LIMIT 1
        """,
            (district_code, state_code),
        )
        names_result = cur.fetchone()
        state_name = (
            names_result["state_name"] if names_result else f"State {state_code}"
        )
        district_name = (
            names_result["district_name"]
            if names_result
            else f"District {district_code}"
        )

        # Get detailed case data for linked beeswarm (join both tables)
        cur.execute(
            """
            SELECT 
                a.cnr_number,
                a.case_age_days,
                COALESCE(b.avg_days_between_hearings, 0) as avg_days_between_hearings,
                COALESCE(b.n_intervals, 0) as n_intervals,
                (COALESCE(b.n_intervals, 0) + 1) as number_of_hearings
            FROM age_by_cnr_2025 a
            LEFT JOIN avg_days_between_hearings_state_districts_2025 b
                ON a.cnr_number = b.cnr_number
            WHERE a.state_code = %s AND a.district_code = %s
              AND a.cnr_number <> ''
              AND a.cnr_number NOT LIKE 'E%%'
              AND a.cnr_number NOT ILIKE '%%No CNR%%'
              AND a.cnr_number NOT ILIKE '%%No Records%%'
            ORDER BY a.case_age_days
        """,
            (state_code, district_code),
        )
        case_data = cur.fetchall()

        # Get total pending cases from raw pending table
        cur.execute(
            """
            SELECT COUNT(DISTINCT cnr_number) as total_pending
            FROM cnr_murder_sep_2025_pending
            WHERE state_code = %s AND district_code = %s
              AND cnr_number <> ''
              AND cnr_number NOT LIKE 'E0%%'
              AND cnr_number NOT ILIKE '%%No CNR%%'
              AND cnr_number NOT ILIKE '%%No Records%%'
        """,
            (state_code, district_code),
        )
        total_pending_result = cur.fetchone()
        total_pending = (
            total_pending_result["total_pending"] if total_pending_result else 0
        )

        # Get age statistics from age table (only cases with valid age data)
        cur.execute(
            """
            SELECT 
                AVG(case_age_days) as avg_age,
                MIN(case_age_days) as min_age,
                MAX(case_age_days) as max_age,
                PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY case_age_days) as median_age
            FROM age_by_cnr_2025 
            WHERE state_code = %s AND district_code = %s
              AND cnr_number <> ''
              AND cnr_number NOT LIKE 'E%%'
              AND cnr_number NOT ILIKE '%%No CNR%%'
              AND cnr_number NOT ILIKE '%%No Records%%'
        """,
            (state_code, district_code),
        )
        summary = cur.fetchone()

        cur.close()
        return_connection(conn)

        if not case_data:
            raise HTTPException(
                status_code=404, detail="No data found for this district"
            )

        # Add total_pending to summary
        summary_with_total = dict(summary)
        summary_with_total["total_cases"] = total_pending

        return {
            "state_code": state_code,
            "district_code": district_code,
            "state_name": state_name,
            "district_name": district_name,
            "case_data": case_data,
            "summary": summary_with_total,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.get(
    "/api/state-district/{state_code}/{district_code}/courts",
    dependencies=[Depends(verify_api_key)],
)
def get_courts_by_district(state_code: str, district_code: str):
    """Get list of all courts in a specific district with case counts and court names"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(
            """
            SELECT 
                cnr.court_code,
                c.court_name,
                COUNT(DISTINCT cnr.cnr_number) as case_count
            FROM cnr_murder_sep_2025_pending cnr
            LEFT JOIN courts c 
                ON c.state_code = cnr.state_code 
                AND c.district_code = cnr.district_code 
                AND SPLIT_PART(c.court_code, '@', 1) = cnr.court_code
            WHERE cnr.state_code = %s 
              AND cnr.district_code = %s
              AND cnr.cnr_number <> ''
              AND cnr.cnr_number NOT LIKE 'E0%%'
              AND cnr.cnr_number NOT ILIKE '%%No CNR%%'
              AND cnr.cnr_number NOT ILIKE '%%No Records%%'
            GROUP BY cnr.court_code, c.court_name
            ORDER BY case_count DESC
        """,
            (state_code, district_code),
        )
        courts = cur.fetchall()
        cur.close()
        return_connection(conn)
        return courts
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.get(
    "/api/state-district-court/{state_code}/{district_code}/{court_code}/stats",
    dependencies=[Depends(verify_api_key)],
)
def get_court_stats(state_code: str, district_code: str, court_code: str):
    """Get statistics for a specific court with linked beeswarm data"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()

        # Get state, district, and court names
        cur.execute(
            """
            SELECT 
                s.state_name,
                d.district_name,
                c.court_name
            FROM states s
            LEFT JOIN districts d 
                ON d.state_code = s.state_code 
                AND d.district_code = %s
            LEFT JOIN courts c
                ON c.state_code = s.state_code
                AND c.district_code = %s
                AND c.court_code = %s
            WHERE s.state_code = %s
            LIMIT 1
        """,
            (district_code, district_code, court_code, state_code),
        )
        names_result = cur.fetchone()
        state_name = (
            names_result["state_name"] if names_result else f"State {state_code}"
        )
        district_name = (
            names_result["district_name"]
            if names_result
            else f"District {district_code}"
        )
        court_name = (
            names_result["court_name"]
            if names_result and names_result["court_name"]
            else f"Court {court_code}"
        )

        # Get detailed case data for linked beeswarm (join both tables)
        cur.execute(
            """
            SELECT 
                a.cnr_number,
                a.case_age_days,
                COALESCE(b.avg_days_between_hearings, 0) as avg_days_between_hearings,
                COALESCE(b.n_intervals, 0) as n_intervals,
                (COALESCE(b.n_intervals, 0) + 1) as number_of_hearings
            FROM age_by_cnr_2025 a
            LEFT JOIN avg_days_between_hearings_state_districts_2025 b
                ON a.cnr_number = b.cnr_number
            WHERE a.state_code = %s 
              AND a.district_code = %s 
              AND a.court_code = %s
              AND a.cnr_number <> ''
              AND a.cnr_number NOT LIKE 'E%%'
              AND a.cnr_number NOT ILIKE '%%No CNR%%'
              AND a.cnr_number NOT ILIKE '%%No Records%%'
            ORDER BY a.case_age_days
        """,
            (state_code, district_code, court_code),
        )
        case_data = cur.fetchall()

        # Get total pending cases from raw pending table
        cur.execute(
            """
            SELECT COUNT(DISTINCT cnr_number) as total_pending
            FROM cnr_murder_sep_2025_pending
            WHERE state_code = %s 
              AND district_code = %s 
              AND court_code = %s
              AND cnr_number <> ''
              AND cnr_number NOT LIKE 'E0%%'
              AND cnr_number NOT ILIKE '%%No CNR%%'
              AND cnr_number NOT ILIKE '%%No Records%%'
        """,
            (state_code, district_code, court_code),
        )
        total_pending_result = cur.fetchone()
        total_pending = (
            total_pending_result["total_pending"] if total_pending_result else 0
        )

        # Get age statistics from age table (only cases with valid age data)
        cur.execute(
            """
            SELECT 
                AVG(case_age_days) as avg_age,
                MIN(case_age_days) as min_age,
                MAX(case_age_days) as max_age,
                PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY case_age_days) as median_age
            FROM age_by_cnr_2025 
            WHERE state_code = %s 
              AND district_code = %s 
              AND court_code = %s
              AND cnr_number <> ''
              AND cnr_number NOT LIKE 'E%%'
              AND cnr_number NOT ILIKE '%%No CNR%%'
              AND cnr_number NOT ILIKE '%%No Records%%'
        """,
            (state_code, district_code, court_code),
        )
        summary = cur.fetchone()

        cur.close()
        return_connection(conn)

        if not case_data:
            raise HTTPException(status_code=404, detail="No data found for this court")

        # Add total_pending to summary
        summary_with_total = dict(summary)
        summary_with_total["total_cases"] = total_pending

        return {
            "state_code": state_code,
            "district_code": district_code,
            "court_code": court_code,
            "state_name": state_name,
            "district_name": district_name,
            "court_name": court_name,
            "case_data": case_data,
            "summary": summary_with_total,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.get("/api/states", dependencies=[Depends(verify_api_key)])
def get_all_states():
    """Get list of all states with case counts"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(
            """
            SELECT 
                state_code,
                COUNT(DISTINCT cnr_number) as case_count
            FROM cnr_murder_sep_2025_pending
            WHERE cnr_number <> ''
              AND cnr_number NOT LIKE 'E0%%'
              AND cnr_number NOT ILIKE '%%No CNR%%'
              AND cnr_number NOT ILIKE '%%No Records%%'
            GROUP BY state_code
            ORDER BY state_code
        """
        )
        states = cur.fetchall()
        cur.close()
        return_connection(conn)
        return states
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.get("/api/states/sexual-assault", dependencies=[Depends(verify_api_key)])
def get_all_states_sa():
    """Get list of all states with sexual assault case counts (excluding cases also in murder)"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(
            """
            SELECT 
                state_code,
                COUNT(DISTINCT cnr_number) as case_count
            FROM cnr_sa_sep_2025_pending sa
            WHERE sa.cnr_number <> ''
              AND sa.cnr_number NOT LIKE 'E0%%'
              AND sa.cnr_number NOT ILIKE '%%No CNR%%'
              AND sa.cnr_number NOT ILIKE '%%No Records%%'
              AND NOT EXISTS (
                SELECT 1
                FROM cnr_murder_sep_2025_pending m
                WHERE m.cnr_number = sa.cnr_number
                  AND m.cnr_number <> ''
                  AND m.cnr_number NOT LIKE 'E0%%'
                  AND m.cnr_number NOT ILIKE '%%No CNR%%'
                  AND m.cnr_number NOT ILIKE '%%No Records%%'
              )
            GROUP BY state_code
            ORDER BY state_code
        """
        )
        states = cur.fetchall()
        cur.close()
        return_connection(conn)
        return states
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.get("/api/states/attempted-murder", dependencies=[Depends(verify_api_key)])
def get_all_states_am():
    """Get list of all states with attempted murder case counts (excluding cases also in murder or sexual assault)"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(
            """
            SELECT 
                state_code,
                COUNT(DISTINCT cnr_number) as case_count
            FROM cnr_attempted_murder_sep_2025_pending am
            WHERE am.cnr_number <> ''
              AND am.cnr_number NOT LIKE 'E0%%'
              AND am.cnr_number NOT ILIKE '%%No CNR%%'
              AND am.cnr_number NOT ILIKE '%%No Records%%'
              AND NOT EXISTS (
                SELECT 1
                FROM cnr_murder_sep_2025_pending m
                WHERE m.cnr_number = am.cnr_number
                  AND m.cnr_number <> ''
                  AND m.cnr_number NOT LIKE 'E0%%'
                  AND m.cnr_number NOT ILIKE '%%No CNR%%'
                  AND m.cnr_number NOT ILIKE '%%No Records%%'
              )
              AND NOT EXISTS (
                SELECT 1
                FROM cnr_sa_sep_2025_pending sa
                WHERE sa.cnr_number = am.cnr_number
                  AND sa.cnr_number <> ''
                  AND sa.cnr_number NOT LIKE 'E0%%'
                  AND sa.cnr_number NOT ILIKE '%%No CNR%%'
                  AND sa.cnr_number NOT ILIKE '%%No Records%%'
              )
            GROUP BY state_code
            ORDER BY state_code
        """
        )
        states = cur.fetchall()
        cur.close()
        return_connection(conn)
        return states
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.get(
    "/api/states/{state_code}/districts/sexual-assault",
    dependencies=[Depends(verify_api_key)],
)
def get_districts_by_state_sa(state_code: str):
    """Get all districts in a state with sexual assault case counts (excluding cases also in murder)"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()

        # Get state name
        cur.execute(
            """
            SELECT state_name
            FROM states
            WHERE state_code = %s
            LIMIT 1
            """,
            (state_code,),
        )
        state_result = cur.fetchone()
        if not state_result:
            cur.close()
            return_connection(conn)
            raise HTTPException(status_code=404, detail="State not found")

        # Get districts with case counts (excluding CNRs also in murder table)
        cur.execute(
            """
            SELECT 
                a.state_code,
                a.district_code,
                d.district_name,
                COUNT(DISTINCT a.cnr_number) as case_count
            FROM cnr_sa_sep_2025_pending a
            LEFT JOIN districts d 
                ON d.state_code = a.state_code 
                AND d.district_code = a.district_code
            WHERE a.state_code = %s
              AND a.cnr_number <> ''
              AND a.cnr_number NOT LIKE 'E0%%'
              AND a.cnr_number NOT ILIKE '%%No CNR%%'
              AND a.cnr_number NOT ILIKE '%%No Records%%'
              AND NOT EXISTS (
                SELECT 1
                FROM cnr_murder_sep_2025_pending m
                WHERE m.cnr_number = a.cnr_number
                  AND m.cnr_number <> ''
                  AND m.cnr_number NOT LIKE 'E0%%'
                  AND m.cnr_number NOT ILIKE '%%No CNR%%'
                  AND m.cnr_number NOT ILIKE '%%No Records%%'
              )
            GROUP BY a.state_code, a.district_code, d.district_name
            ORDER BY case_count DESC
        """,
            (state_code,),
        )

        districts = cur.fetchall()
        cur.close()
        return_connection(conn)

        return {
            "state_name": state_result["state_name"] if state_result else state_code,
            "districts": districts,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.get(
    "/api/states/{state_code}/districts/attempted-murder",
    dependencies=[Depends(verify_api_key)],
)
def get_districts_by_state_am(state_code: str):
    """Get all districts in a state with attempted murder case counts"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()

        # Get state name
        cur.execute(
            """
            SELECT state_name
            FROM states
            WHERE state_code = %s
            LIMIT 1
            """,
            (state_code,),
        )
        state_result = cur.fetchone()
        if not state_result:
            cur.close()
            return_connection(conn)
            raise HTTPException(status_code=404, detail="State not found")

        # Get districts with case counts (excluding cases also in murder or sexual assault)
        cur.execute(
            """
            SELECT 
                a.state_code,
                a.district_code,
                d.district_name,
                COUNT(DISTINCT a.cnr_number) as case_count
            FROM cnr_attempted_murder_sep_2025_pending a
            LEFT JOIN districts d 
                ON d.state_code = a.state_code 
                AND d.district_code = a.district_code
            WHERE a.state_code = %s
              AND a.cnr_number <> ''
              AND a.cnr_number NOT LIKE 'E0%%'
              AND a.cnr_number NOT ILIKE '%%No CNR%%'
              AND a.cnr_number NOT ILIKE '%%No Records%%'
              AND NOT EXISTS (
                SELECT 1
                FROM cnr_murder_sep_2025_pending m
                WHERE m.cnr_number = a.cnr_number
                  AND m.cnr_number <> ''
                  AND m.cnr_number NOT LIKE 'E0%%'
                  AND m.cnr_number NOT ILIKE '%%No CNR%%'
                  AND m.cnr_number NOT ILIKE '%%No Records%%'
              )
              AND NOT EXISTS (
                SELECT 1
                FROM cnr_sa_sep_2025_pending sa
                WHERE sa.cnr_number = a.cnr_number
                  AND sa.cnr_number <> ''
                  AND sa.cnr_number NOT LIKE 'E0%%'
                  AND sa.cnr_number NOT ILIKE '%%No CNR%%'
                  AND sa.cnr_number NOT ILIKE '%%No Records%%'
              )
            GROUP BY a.state_code, a.district_code, d.district_name
            ORDER BY case_count DESC
        """,
            (state_code,),
        )

        districts = cur.fetchall()
        cur.close()
        return_connection(conn)

        return {
            "state_name": state_result["state_name"] if state_result else state_code,
            "districts": districts,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.get("/api/states/{state_code}/districts", dependencies=[Depends(verify_api_key)])
def get_districts_by_state(state_code: str, state_name: str | None = None):
    """Get all districts in a state with case counts"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        if state_name is None:
            cur.execute(
                """
                SELECT state_name
                FROM avg_days_between_hearings_state_districts_2025
                WHERE state_code = %s
                LIMIT 1
                """,
                (state_code,),
            )
        else:
            cur.execute(
                """
                SELECT state_name
                FROM avg_days_between_hearings_state_districts_2025
                WHERE state_code = %s AND state_name = %s
                LIMIT 1
                """,
                (state_code, state_name),
            )

        state_result = cur.fetchone()
        if not state_result:
            cur.close()
            return_connection(conn)
            raise HTTPException(status_code=404, detail="State not found")

        # Get districts with names, case counts, and net change from pending table
        cur.execute(
            """
            WITH 
              cases_2024 AS (
                SELECT district_code, COUNT(DISTINCT cnr_number) as count_2024
                FROM cnr_murder_sep_2024_pending
                WHERE state_code = %s
                  AND cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
                GROUP BY district_code
              ),
              cases_2025 AS (
                SELECT district_code, COUNT(DISTINCT cnr_number) as count_2025
                FROM cnr_murder_sep_2025_pending
                WHERE state_code = %s
                  AND cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
                GROUP BY district_code
              ),
              disposed_cases AS (
                SELECT district_code, COUNT(DISTINCT cnr_number) as disposed
                FROM cnr_murder_disposed_between_2024_2025
                WHERE state_code = %s
                  AND cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
                GROUP BY district_code
              ),
              new_cases AS (
                SELECT district_code, COUNT(DISTINCT cnr_number) as new_count
                FROM cnr_murder_sep_2025_pending
                WHERE state_code = %s
                  AND cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
                  AND cnr_number NOT IN (
                    SELECT DISTINCT cnr_number 
                    FROM cnr_murder_sep_2024_pending
                    WHERE state_code = %s
                      AND cnr_number <> ''
                      AND cnr_number NOT LIKE 'E0%%'
                      AND cnr_number NOT ILIKE '%%No CNR%%'
                      AND cnr_number NOT ILIKE '%%No Records%%'
                  )
                GROUP BY district_code
              )
            SELECT 
                a.state_code,
                a.district_code,
                d.district_name,
                COUNT(DISTINCT a.cnr_number) as case_count,
                COALESCE(n.new_count, 0) - COALESCE(disp.disposed, 0) as net_change,
                COALESCE(c24.count_2024, 0) as count_2024,
                COALESCE(disp.disposed, 0) as disposed,
                CASE 
                    WHEN COALESCE(c24.count_2024, 0) > 0 
                    THEN ROUND((COALESCE(disp.disposed, 0)::numeric / c24.count_2024 * 100), 2)
                    ELSE 0
                END as disposal_rate_pct
            FROM cnr_murder_sep_2025_pending a
            LEFT JOIN districts d 
                ON d.state_code = a.state_code 
                AND d.district_code = a.district_code
            LEFT JOIN new_cases n ON n.district_code = a.district_code
            LEFT JOIN disposed_cases disp ON disp.district_code = a.district_code
            LEFT JOIN cases_2024 c24 ON c24.district_code = a.district_code
            WHERE a.state_code = %s
              AND a.cnr_number <> ''
              AND a.cnr_number NOT LIKE 'E0%%'
              AND a.cnr_number NOT ILIKE '%%No CNR%%'
              AND a.cnr_number NOT ILIKE '%%No Records%%'
            GROUP BY a.state_code, a.district_code, d.district_name, n.new_count, disp.disposed, c24.count_2024
            ORDER BY case_count DESC
        """,
            (state_code, state_code, state_code, state_code, state_code, state_code),
        )

        districts = cur.fetchall()
        cur.close()
        return_connection(conn)

        return {
            "state_name": state_result["state_name"] if state_result else state_code,
            "districts": districts,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.get(
    "/api/state-district/{state_code}/{district_code}/case-flow",
    dependencies=[Depends(verify_api_key)],
)
def get_district_case_flow(state_code: str, district_code: str):
    """Get case flow analysis for a district (2024 vs 2025)"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()

        # Get case flow metrics with proper tracking of disposed and duplicate CNRs
        cur.execute(
            """
            WITH 
              -- Sep 2024 baseline (exclude E0 error codes)
              cases_2024 AS (
                SELECT DISTINCT cnr_number 
                FROM cnr_murder_sep_2024_pending
                WHERE state_code = %s AND district_code = %s
                  AND cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
              ),
              -- Sep 2025 current (exclude E0 only - trust the pending table)
              cases_2025 AS (
                SELECT DISTINCT cnr_number 
                FROM cnr_murder_sep_2025_pending
                WHERE state_code = %s AND district_code = %s
                  AND cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
              ),
              -- Actually disposed cases (exclude E0, INCLUDE the 745 duplicates)
              cases_disposed AS (
                SELECT DISTINCT cnr_number
                FROM cnr_murder_disposed_between_2024_2025
                WHERE state_code = %s AND district_code = %s
                  AND cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
              ),
              -- Hanging CNRs (in 2024, not in 2025 pending, not disposed)
              hanging_cnrs AS (
                SELECT cnr_number FROM cases_2024
                WHERE cnr_number NOT IN (SELECT cnr_number FROM cases_2025)
                  AND cnr_number NOT IN (SELECT cnr_number FROM cases_disposed)
              )
            SELECT 
              (SELECT COUNT(*) FROM cases_2024) AS total_2024,
              (SELECT COUNT(*) FROM cases_2025) AS total_2025,
              (SELECT COUNT(*) FROM cases_disposed) AS disposed,
              (SELECT COUNT(*) FROM hanging_cnrs) AS hanging,
              (SELECT COUNT(*) 
               FROM cases_2025 
               WHERE cnr_number NOT IN (SELECT cnr_number FROM cases_2024)
              ) AS new_cases,
              (SELECT COUNT(*) 
               FROM cases_2024 
               WHERE cnr_number IN (SELECT cnr_number FROM cases_2025)
              ) AS continuing
        """,
            (
                state_code,
                district_code,
                state_code,
                district_code,
                state_code,
                district_code,
            ),
        )

        flow = cur.fetchone()

        # Calculate metrics using database counts
        total_2024_raw = flow["total_2024"] or 0
        total_2025 = flow["total_2025"] or 0
        disposed = flow["disposed"] or 0
        hanging = flow["hanging"] or 0
        new_cases = flow["new_cases"] or 0
        continuing = flow["continuing"] or 0

        # Adjust 2024 count to exclude hanging cases (we can't track them)
        total_2024 = total_2024_raw - hanging

        # Net change = new cases - disposed (hanging already excluded from base)
        net_change = new_cases - disposed

        disposal_rate = (disposed / total_2024_raw * 100) if total_2024_raw > 0 else 0
        hanging_rate = (hanging / total_2024_raw * 100) if total_2024_raw > 0 else 0

        cur.close()
        return_connection(conn)

        return {
            "state_code": state_code,
            "district_code": district_code,
            "period": "Sep 2024 - Sep 2025",
            "metrics": {
                "total_2024": total_2024,  # Adjusted to exclude hanging
                "total_2025": total_2025,
                "new_cases_added": new_cases,
                "cases_disposed": disposed,
                "hanging_cnrs": hanging,
                "cases_continuing": continuing,
                "net_change": net_change,
                "disposal_rate_pct": round(disposal_rate, 2),
                "hanging_rate_pct": round(hanging_rate, 2),
            },
            "note": "Net change = New cases - Disposed. The 2024 baseline excludes hanging cases (cases that disappeared from tracking). Math: 2024 (trackable) + Net change = 2025.",
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.get("/api/states/{state_code}/judge-ratio", dependencies=[Depends(verify_api_key)])
def get_state_judge_ratio(state_code: str):
    """Get judge-to-case ratio for a specific state (Murder cases)"""
    try:
        import json
        import os

        # Load the pre-computed ratios from JSON file
        json_path = os.path.join(
            os.path.dirname(__file__), "..", "state_judge_case_ratios.json"
        )

        if not os.path.exists(json_path):
            raise HTTPException(status_code=404, detail="Judge ratio data not found")

        with open(json_path, "r") as f:
            all_ratios = json.load(f)

        # Find the state data
        state_data = None
        for state in all_ratios:
            if state["state_code"] == state_code:
                state_data = state
                break

        if not state_data:
            raise HTTPException(
                status_code=404,
                detail=f"No judge ratio data found for state code {state_code}",
            )

        return state_data
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Error loading judge ratio data: {str(e)}"
        )


@app.get(
    "/api/states/{state_code}/judge-ratio/sexual-assault",
    dependencies=[Depends(verify_api_key)],
)
def get_state_judge_ratio_sa(state_code: str):
    """Get judge-to-case ratio for Sexual Assault cases"""
    try:
        import json
        import os

        # Load judge data from JSON file
        json_path = os.path.join(
            os.path.dirname(__file__), "..", "state_judge_case_ratios.json"
        )

        if not os.path.exists(json_path):
            raise HTTPException(status_code=404, detail="Judge ratio data not found")

        with open(json_path, "r") as f:
            all_ratios = json.load(f)

        # Find the state judge data
        state_data = None
        for state in all_ratios:
            if state["state_code"] == state_code:
                state_data = state
                break

        if not state_data:
            raise HTTPException(
                status_code=404,
                detail=f"No judge data found for state code {state_code}",
            )

        # Get Sexual Assault case count for this state (excluding cases also in murder)
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(
            """
            SELECT COUNT(DISTINCT cnr_number) as case_count
            FROM cnr_sa_sep_2025_pending sa
            WHERE sa.state_code = %s
              AND sa.cnr_number <> ''
              AND sa.cnr_number NOT LIKE 'E0%%'
              AND sa.cnr_number NOT ILIKE '%%No CNR%%'
              AND sa.cnr_number NOT ILIKE '%%No Records%%'
              AND NOT EXISTS (
                SELECT 1
                FROM cnr_murder_sep_2025_pending m
                WHERE m.cnr_number = sa.cnr_number
                  AND m.cnr_number <> ''
                  AND m.cnr_number NOT LIKE 'E0%%'
                  AND m.cnr_number NOT ILIKE '%%No CNR%%'
                  AND m.cnr_number NOT ILIKE '%%No Records%%'
              )
        """,
            (state_code,),
        )
        result = cur.fetchone()
        cur.close()
        return_connection(conn)

        pending_cases = result["case_count"] if result else 0
        working_judges = state_data["working_judges"]
        cases_per_judge = (
            round(pending_cases / working_judges, 1) if working_judges > 0 else 0
        )

        return {
            "state_code": state_code,
            "state_name": state_data["state_name"],
            "case_type": "Sexual Assault (IPC 376)",
            "pending_cases": pending_cases,
            "working_judges": working_judges,
            "sanctioned_judges": state_data["sanctioned_judges"],
            "vacant_positions": state_data["vacant_positions"],
            "vacancy_rate_pct": state_data["vacancy_rate_pct"],
            "cases_per_judge": cases_per_judge,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Error calculating judge ratio: {str(e)}"
        )


@app.get(
    "/api/states/{state_code}/judge-ratio/attempted-murder",
    dependencies=[Depends(verify_api_key)],
)
def get_state_judge_ratio_am(state_code: str):
    """Get judge-to-case ratio for Attempted Murder cases"""
    try:
        import json
        import os

        # Load judge data from JSON file
        json_path = os.path.join(
            os.path.dirname(__file__), "..", "state_judge_case_ratios.json"
        )

        if not os.path.exists(json_path):
            raise HTTPException(status_code=404, detail="Judge ratio data not found")

        with open(json_path, "r") as f:
            all_ratios = json.load(f)

        # Find the state judge data
        state_data = None
        for state in all_ratios:
            if state["state_code"] == state_code:
                state_data = state
                break

        if not state_data:
            raise HTTPException(
                status_code=404,
                detail=f"No judge data found for state code {state_code}",
            )

        # Get Attempted Murder case count for this state (excluding cases also in murder or sexual assault)
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(
            """
            SELECT COUNT(DISTINCT cnr_number) as case_count
            FROM cnr_attempted_murder_sep_2025_pending am
            WHERE am.state_code = %s
              AND am.cnr_number <> ''
              AND am.cnr_number NOT LIKE 'E0%%'
              AND am.cnr_number NOT ILIKE '%%No CNR%%'
              AND am.cnr_number NOT ILIKE '%%No Records%%'
              AND NOT EXISTS (
                SELECT 1
                FROM cnr_murder_sep_2025_pending m
                WHERE m.cnr_number = am.cnr_number
                  AND m.cnr_number <> ''
                  AND m.cnr_number NOT LIKE 'E0%%'
                  AND m.cnr_number NOT ILIKE '%%No CNR%%'
                  AND m.cnr_number NOT ILIKE '%%No Records%%'
              )
              AND NOT EXISTS (
                SELECT 1
                FROM cnr_sa_sep_2025_pending sa
                WHERE sa.cnr_number = am.cnr_number
                  AND sa.cnr_number <> ''
                  AND sa.cnr_number NOT LIKE 'E0%%'
                  AND sa.cnr_number NOT ILIKE '%%No CNR%%'
                  AND sa.cnr_number NOT ILIKE '%%No Records%%'
              )
        """,
            (state_code,),
        )
        result = cur.fetchone()
        cur.close()
        return_connection(conn)

        pending_cases = result["case_count"] if result else 0
        working_judges = state_data["working_judges"]
        cases_per_judge = (
            round(pending_cases / working_judges, 1) if working_judges > 0 else 0
        )

        return {
            "state_code": state_code,
            "state_name": state_data["state_name"],
            "case_type": "Attempted Murder (IPC 307)",
            "pending_cases": pending_cases,
            "working_judges": working_judges,
            "sanctioned_judges": state_data["sanctioned_judges"],
            "vacant_positions": state_data["vacant_positions"],
            "vacancy_rate_pct": state_data["vacancy_rate_pct"],
            "cases_per_judge": cases_per_judge,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Error calculating judge ratio: {str(e)}"
        )


@app.get("/api/judge-ratios/all", dependencies=[Depends(verify_api_key)])
def get_all_judge_ratios():
    """Get judge-to-case ratios for all states"""
    try:
        import json
        import os

        # Load the pre-computed ratios from JSON file
        json_path = os.path.join(
            os.path.dirname(__file__), "..", "state_judge_case_ratios.json"
        )

        if not os.path.exists(json_path):
            raise HTTPException(status_code=404, detail="Judge ratio data not found")

        with open(json_path, "r") as f:
            all_ratios = json.load(f)

        return {
            "states": all_ratios,
            "summary": {
                "total_pending": sum(s["pending_cases"] for s in all_ratios),
                "total_disposed": sum(s["disposed_cases"] for s in all_ratios),
                "total_working_judges": sum(s["working_judges"] for s in all_ratios),
                "national_cases_per_judge": round(
                    sum(s["pending_cases"] for s in all_ratios)
                    / sum(s["working_judges"] for s in all_ratios),
                    1,
                ),
            },
        }
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Error loading judge ratio data: {str(e)}"
        )


@app.get("/api/insights/national", dependencies=[Depends(verify_api_key)])
def get_national_insights():
    """Get national-level insights and state comparisons"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()

        # National summary with proper handling of disposed, hanging, and duplicate CNRs
        cur.execute(
            """
            WITH 
              -- 745 CNRs that appear in both 2025 pending and disposed (exclude from pending, include in disposed)
              duplicate_cnrs AS (
                SELECT DISTINCT p.cnr_number
                FROM cnr_murder_sep_2025_pending p
                INNER JOIN cnr_murder_disposed_between_2024_2025 d
                  ON p.cnr_number = d.cnr_number
              ),
              cases_2024 AS (
                SELECT DISTINCT cnr_number 
                FROM cnr_murder_sep_2024_pending
                WHERE cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
              ),
              cases_2025 AS (
                SELECT DISTINCT cnr_number 
                FROM cnr_murder_sep_2025_pending
                WHERE cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
                  AND cnr_number NOT IN (SELECT cnr_number FROM duplicate_cnrs)
              ),
              cases_disposed AS (
                SELECT DISTINCT cnr_number
                FROM cnr_murder_disposed_between_2024_2025
                WHERE cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
              ),
              hanging_cnrs AS (
                SELECT cnr_number FROM cases_2024
                WHERE cnr_number NOT IN (SELECT cnr_number FROM cases_2025)
                  AND cnr_number NOT IN (SELECT cnr_number FROM cases_disposed)
              )
            SELECT 
              (SELECT COUNT(*) FROM cases_2024) AS total_2024,
              (SELECT COUNT(*) FROM cases_2025) AS total_2025,
              (SELECT COUNT(*) FROM cases_2025 
               WHERE cnr_number NOT IN (SELECT cnr_number FROM cases_2024)) AS new_cases,
              (SELECT COUNT(*) FROM cases_disposed) AS disposed_cases,
              (SELECT COUNT(*) FROM hanging_cnrs) AS hanging_cases
        """
        )
        national = cur.fetchone()

        # Case age statistics
        cur.execute(
            """
            SELECT 
                AVG(case_age_days) as avg_age,
                PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY case_age_days) as median_age,
                MIN(case_age_days) as min_age,
                MAX(case_age_days) as max_age
            FROM age_by_cnr
        """
        )
        age_stats = cur.fetchone()

        # State-level case flow with proper handling
        cur.execute(
            """
            WITH 
              -- Duplicate CNRs in both 2025 pending and disposed
              duplicate_cnrs AS (
                SELECT DISTINCT p.cnr_number
                FROM cnr_murder_sep_2025_pending p
                INNER JOIN cnr_murder_disposed_between_2024_2025 d
                  ON p.cnr_number = d.cnr_number
              ),
              cases_2024_by_state AS (
                SELECT state_code, COUNT(DISTINCT cnr_number) as total
                FROM cnr_murder_sep_2024_pending
                WHERE cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
                GROUP BY state_code
              ),
              cases_2025_by_state AS (
                SELECT state_code, COUNT(DISTINCT cnr_number) as total
                FROM cnr_murder_sep_2025_pending
                WHERE cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
                  AND cnr_number NOT IN (SELECT cnr_number FROM duplicate_cnrs)
                GROUP BY state_code
              ),
              disposed_by_state AS (
                SELECT state_code, COUNT(DISTINCT cnr_number) as disposed
                FROM cnr_murder_disposed_between_2024_2025
                WHERE cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
                GROUP BY state_code
              ),
              new_cases_by_state AS (
                SELECT state_code, COUNT(DISTINCT cnr_number) as new_cases
                FROM cnr_murder_sep_2025_pending
                WHERE cnr_number NOT IN (SELECT cnr_number FROM cnr_murder_sep_2024_pending)
                  AND cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
                  AND cnr_number NOT IN (SELECT cnr_number FROM duplicate_cnrs)
                GROUP BY state_code
              )
            SELECT 
              COALESCE(c24.state_code, c25.state_code, n.state_code, d.state_code) as state_code,
              s.state_name,
              COALESCE(c24.total, 0) as total_2024,
              COALESCE(c25.total, 0) as total_2025,
              COALESCE(n.new_cases, 0) as new_cases,
              COALESCE(d.disposed, 0) as disposed,
              COALESCE(n.new_cases, 0) - COALESCE(d.disposed, 0) as net_change,
              CASE 
                WHEN COALESCE(c24.total, 0) > 0 
                THEN ROUND((COALESCE(d.disposed, 0)::DECIMAL / c24.total * 100), 2)
                ELSE 0
              END as disposal_rate_pct
            FROM cases_2024_by_state c24
            FULL OUTER JOIN cases_2025_by_state c25 ON c24.state_code = c25.state_code
            FULL OUTER JOIN new_cases_by_state n ON COALESCE(c24.state_code, c25.state_code) = n.state_code
            FULL OUTER JOIN disposed_by_state d ON COALESCE(c24.state_code, c25.state_code, n.state_code) = d.state_code
            LEFT JOIN states s ON COALESCE(c24.state_code, c25.state_code, n.state_code, d.state_code) = s.state_code
            ORDER BY disposal_rate_pct DESC
        """
        )
        state_flows = cur.fetchall()

        # Top performers based on actual disposal
        cur.execute(
            """
            WITH 
              cases_2024_by_state AS (
                SELECT state_code, COUNT(DISTINCT cnr_number) as total_2024
                FROM cnr_murder_sep_2024_pending
                WHERE cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
                GROUP BY state_code
              ),
              disposed_by_state AS (
                SELECT state_code, COUNT(DISTINCT cnr_number) as disposed
                FROM cnr_murder_disposed_between_2024_2025
                WHERE cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
                GROUP BY state_code
              ),
              state_disposal AS (
                SELECT 
                  c24.state_code,
                  s.state_name,
                  c24.total_2024,
                  COALESCE(d.disposed, 0) as disposed,
                  CASE 
                    WHEN c24.total_2024 > 0 
                    THEN ROUND((COALESCE(d.disposed, 0)::DECIMAL / c24.total_2024 * 100), 2)
                    ELSE 0
                  END as disposal_rate
                FROM cases_2024_by_state c24
                LEFT JOIN disposed_by_state d ON c24.state_code = d.state_code
                LEFT JOIN states s ON c24.state_code = s.state_code
                WHERE c24.total_2024 > 10
              )
            SELECT * FROM state_disposal
            ORDER BY disposal_rate DESC
            LIMIT 5
        """
        )
        top_performers = cur.fetchall()

        # Bottom performers based on actual disposal
        cur.execute(
            """
            WITH 
              cases_2024_by_state AS (
                SELECT state_code, COUNT(DISTINCT cnr_number) as total_2024
                FROM cnr_murder_sep_2024_pending
                WHERE cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
                GROUP BY state_code
              ),
              disposed_by_state AS (
                SELECT state_code, COUNT(DISTINCT cnr_number) as disposed
                FROM cnr_murder_disposed_between_2024_2025
                WHERE cnr_number <> ''
                  AND cnr_number NOT LIKE 'E0%%'
                  AND cnr_number NOT ILIKE '%%No CNR%%'
                  AND cnr_number NOT ILIKE '%%No Records%%'
                GROUP BY state_code
              ),
              state_disposal AS (
                SELECT 
                  c24.state_code,
                  s.state_name,
                  c24.total_2024,
                  COALESCE(d.disposed, 0) as disposed,
                  CASE 
                    WHEN c24.total_2024 > 0 
                    THEN ROUND((COALESCE(d.disposed, 0)::DECIMAL / c24.total_2024 * 100), 2)
                    ELSE 0
                  END as disposal_rate
                FROM cases_2024_by_state c24
                LEFT JOIN disposed_by_state d ON c24.state_code = d.state_code
                LEFT JOIN states s ON c24.state_code = s.state_code
                WHERE c24.total_2024 > 10
              )
            SELECT * FROM state_disposal
            ORDER BY disposal_rate ASC
            LIMIT 5
        """
        )
        bottom_performers = cur.fetchall()

        cur.close()
        return_connection(conn)

        # Calculate national metrics
        total_2024 = national["total_2024"] or 0
        total_2025 = national["total_2025"] or 0
        new_cases = national["new_cases"] or 0
        disposed = national["disposed_cases"] or 0
        hanging = national["hanging_cases"] or 0
        net_change = new_cases - disposed - hanging
        national_disposal_rate = (disposed / total_2024 * 100) if total_2024 > 0 else 0
        national_hanging_rate = (hanging / total_2024 * 100) if total_2024 > 0 else 0

        return {
            "period": "Sep 2024 - Sep 2025",
            "national_summary": {
                "total_2024": total_2024,
                "total_2025": total_2025,
                "new_cases": new_cases,
                "disposed": disposed,
                "hanging": hanging,
                "net_change": net_change,
                "disposal_rate_pct": round(national_disposal_rate, 2),
                "hanging_rate_pct": round(national_hanging_rate, 2),
                "avg_case_age_days": round(age_stats["avg_age"] or 0, 1),
                "median_case_age_days": round(age_stats["median_age"] or 0, 1),
                "avg_case_age_years": round((age_stats["avg_age"] or 0) / 365, 1),
                "median_case_age_years": round((age_stats["median_age"] or 0) / 365, 1),
            },
            "state_comparisons": [dict(row) for row in state_flows],
            "top_performers": [dict(row) for row in top_performers],
            "bottom_performers": [dict(row) for row in bottom_performers],
            "note": "Disposed from cnr_murder_disposed_between_2024_2025. Hanging CNRs are in 2024 but neither in 2025 nor disposed. 745 duplicate CNRs excluded from 2025 pending, included in disposed.",
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


# =================================================================================
# //-DO NOT USE-//
# =================================================================================


@app.post("/api/items", dependencies=[Depends(verify_api_key)])
def create_item(name: str, description: str):
    """Create new item - requires API key"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO your_table_name (name, description) VALUES (%s, %s) RETURNING *",
            (name, description),
        )
        new_item = cur.fetchone()
        conn.commit()
        cur.close()
        return_connection(conn)
        return new_item
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.put("/api/items/{item_id}", dependencies=[Depends(verify_api_key)])
def update_item(item_id: int, name: str, description: str):
    """Update item - requires API key"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(
            "UPDATE your_table_name SET name = %s, description = %s WHERE id = %s RETURNING *",
            (name, description, item_id),
        )
        updated_item = cur.fetchone()
        conn.commit()
        cur.close()
        return_connection(conn)

        if updated_item is None:
            raise HTTPException(status_code=404, detail="Item not found")
        return updated_item
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@app.delete("/api/items/{item_id}", dependencies=[Depends(verify_api_key)])
def delete_item(item_id: int):
    """Delete item - requires API key"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("DELETE FROM your_table_name WHERE id = %s RETURNING *", (item_id,))
        deleted_item = cur.fetchone()
        conn.commit()
        cur.close()
        return_connection(conn)

        if deleted_item is None:
            raise HTTPException(status_code=404, detail="Item not found")
        return {"message": "Item deleted successfully", "deleted_item": deleted_item}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


# Configure logging for case lookup
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Create downloads directory
DOWNLOADS_DIR = Path("downloads")
DOWNLOADS_DIR.mkdir(exist_ok=True)


@app.post("/api/case-lookup/{cnr_number}", dependencies=[Depends(verify_api_key)])
async def lookup_case(cnr_number: str):
    """
    Fetch complete case data for a given CNR number
    Returns download URL for CSV file
    """
    try:
        # Validate CNR format (basic validation)
        if not cnr_number or len(cnr_number) < 10:
            raise HTTPException(status_code=400, detail="Invalid CNR number format")

        logger.info(f"Processing case lookup request for CNR: {cnr_number}")

        # Fetch complete case data
        case_data = get_complete_case_data(cnr_number, num_threads=5)

        if not case_data:
            raise HTTPException(
                status_code=404,
                detail="No case data found. Please verify the CNR number is correct.",
            )

        # Generate CSV file
        csv_filename = f"{cnr_number}_details.csv"
        csv_path = DOWNLOADS_DIR / csv_filename

        # Write to CSV
        fieldnames = [
            "number_of_hearing",
            "cnr_number",
            "first_hearing_date",
            "judge",
            "business_on_date",
            "next_hearing_date",
            "purpose",
            "business_text",
            "all_acts_and_sections",
            "date_processed",
        ]

        with open(csv_path, "w", newline="", encoding="utf-8") as csvfile:
            writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(case_data)

        logger.info(
            f"Successfully generated CSV for CNR: {cnr_number} with {len(case_data)} hearings"
        )

        return {
            "status": "completed",
            "cnr_number": cnr_number,
            "total_hearings": len(case_data),
            "download_url": f"/api/download/{csv_filename}",
            "message": f"Successfully processed {len(case_data)} hearings",
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error processing case lookup for {cnr_number}: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Failed to process case data: {str(e)}"
        )


@app.get("/api/download/{filename}")
async def download_file(filename: str):
    """
    Download generated case data CSV file
    """
    file_path = DOWNLOADS_DIR / filename

    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found")

    # Security: Ensure filename doesn't contain path traversal
    if ".." in filename or "/" in filename:
        raise HTTPException(status_code=400, detail="Invalid filename")

    return FileResponse(
        path=file_path,
        filename=filename,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )
