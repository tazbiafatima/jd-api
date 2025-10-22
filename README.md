# Justice Delayed - FastAPI Backend

Backend API for the Justice Delayed project, providing case data analysis endpoints for Indian judicial system.

## Features
- Murder (IPC 302) case data and analytics
- Sexual Assault (IPC 376) case data
- Attempted Murder (IPC 307) case data
- District-level statistics
- Judge-to-case ratios
- Case lookup service

## Setup

### Prerequisites
- Python 3.11+
- PostgreSQL database access
- API key

### Installation

1. Clone this repository
```bash
git clone <repo-url>
cd jd-api
```

2. Create virtual environment
```bash
python3.11 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
```

3. Install dependencies
```bash
pip install -r requirements.txt
```

4. Create `.env` file
```bash
cp .env.example .env
# Edit .env with your actual values
```

5. Add `state_judge_case_ratios.json` to the parent directory

### Environment Variables

Create a `.env` file with:
```env
API_KEY=your-secret-api-key-here
DB_HOST=your-database-host
DB_PORT=25060
DB_NAME=defaultdb
DB_USER=your-db-user
DB_PASSWORD=your-db-password
```

**Note:** Use the **private** database hostname when deploying on DigitalOcean droplet in the same VPC.

## Running the API

### Development
```bash
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

### Production (on DO Droplet)
Use systemd service (see deployment guide)

## API Endpoints

- `GET /` - Health check
- `GET /api/states` - Get all states with murder case counts
- `GET /api/states/sexual-assault` - Get all states with SA case counts
- `GET /api/states/attempted-murder` - Get all states with AM case counts
- `GET /api/states/{state_code}/districts/{case_type}` - Get districts for a state
- `GET /api/state-district/{state_code}/{district_code}/stats/{case_type}` - Get district statistics

All protected endpoints require `x-api-key` header.

## Deployment

See `DEPLOY_API_TO_DO.md` in the parent directory for full deployment instructions to DigitalOcean.

## Database Indexes

For optimal performance, ensure these indexes exist:

**Murder table:**
```sql
CREATE INDEX idx_murder_cnr ON cnr_murder_sep_2025_pending(cnr_number);
CREATE INDEX idx_murder_state ON cnr_murder_sep_2025_pending(state_code);
CREATE INDEX idx_murder_state_dist ON cnr_murder_sep_2025_pending(state_code, district_code);
ANALYZE cnr_murder_sep_2025_pending;
```

**Sexual Assault table:**
```sql
CREATE INDEX idx_sa_cnr_number ON cnr_sa_sep_2025_pending(cnr_number);
CREATE INDEX idx_sa_state ON cnr_sa_sep_2025_pending(state_code);
CREATE INDEX idx_sa_state_dist ON cnr_sa_sep_2025_pending(state_code, district_code);
ANALYZE cnr_sa_sep_2025_pending;
```

**Attempted Murder table:**
```sql
CREATE INDEX idx_am_cnr ON cnr_attempted_murder_sep_2025_pending(cnr_number);
CREATE INDEX idx_am_state ON cnr_attempted_murder_sep_2025_pending(state_code);
CREATE INDEX idx_am_state_dist ON cnr_attempted_murder_sep_2025_pending(state_code, district_code);
ANALYZE cnr_attempted_murder_sep_2025_pending;
```

## License

Private project.

