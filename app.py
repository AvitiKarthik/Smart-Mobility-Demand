import os
import re
import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Optional

import bcrypt
import joblib
import pandas as pd
import pymysql
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

# --- Configuration & Setup ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_USER = os.getenv("DB_USER", "root")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
DB_NAME = os.getenv("DB_NAME", "smart_mobility")
SESSION_SECRET = os.getenv("SESSION_SECRET") or secrets.token_hex(32)
COOKIE_SECURE = (
    os.getenv("RENDER", "").lower() == "true"
    or os.getenv("COOKIE_SECURE", "").lower() == "true"
)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Month -> Season mapping (1: Winter, 2: Spring, 3: Summer, 4: Fall)
SEASON_BY_MONTH = {
    12: 1, 1: 1, 2: 1,
    3: 2, 4: 2, 5: 2,
    6: 3, 7: 3, 8: 3,
    9: 4, 10: 4, 11: 4,
}
ALLOWED_GROUP_COLUMNS = {"season", "weather", "workingday", "hour"}

model = joblib.load(os.path.join(BASE_DIR, "model.pkl"))
history_cache = None

app = FastAPI(title="BikePulse API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET,
    session_cookie="bikepulse_session",
    max_age=60 * 60 * 24 * 7,
    same_site="lax",
    https_only=COOKIE_SECURE,
)


# --- MySQL Database Helpers ---

@contextmanager
def get_connection(select_db: bool = True):
    """Open a MySQL connection with SSL support."""

    config = {
        "host": DB_HOST,
        "port": int(DB_PORT),
        "user": DB_USER,
        "password": DB_PASSWORD,
        "cursorclass": pymysql.cursors.DictCursor,
    }

    if select_db:
        config["database"] = DB_NAME

    # Enable SSL for Aiven, but not local MySQL
    if DB_HOST not in ("localhost", "127.0.0.1"):
        config["ssl"] = {
            "ca": os.path.join(BASE_DIR, "ca.pem")
        }

    conn = pymysql.connect(**config)

    try:
        yield conn
        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()



def db_fetch_all(sql: str, params: tuple = ()) -> list[dict]:
    with get_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(sql, params)
            return cursor.fetchall()


def db_fetch_one(sql: str, params: tuple = ()) -> Optional[dict]:
    with get_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(sql, params)
            return cursor.fetchone()


def init_db():
    """Create the database, tables, and 1:N foreign key relationship if they do not exist."""
    with get_connection(select_db=False) as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                f"CREATE DATABASE IF NOT EXISTS `{DB_NAME}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )

    with get_connection() as conn:
        with conn.cursor() as cursor:
            # Parent table (1)
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS investors (
                    investor_id INT AUTO_INCREMENT PRIMARY KEY,
                    full_name VARCHAR(100) NOT NULL,
                    email VARCHAR(150) UNIQUE NOT NULL,
                    password_hash VARCHAR(255) NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                """
            )
            # Child table (N) referencing investors(investor_id)
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS predictions (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    role VARCHAR(32) NOT NULL DEFAULT 'customer',
                    user_id VARCHAR(64) NOT NULL DEFAULT 'guest',
                    investor_id INT NULL,
                    date VARCHAR(10) NOT NULL,
                    hour INT NOT NULL,
                    season INT NOT NULL,
                    temp FLOAT NOT NULL,
                    humidity FLOAT NOT NULL,
                    windspeed FLOAT NOT NULL,
                    weather INT NOT NULL,
                    workingday TINYINT NOT NULL,
                    predicted INT NOT NULL,
                    peak_hour INT NOT NULL,
                    low_hour INT NOT NULL,
                    created DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_user_created (user_id, created),
                    INDEX idx_created (created),
                    INDEX idx_investor_id (investor_id),
                    CONSTRAINT fk_predictions_investor
                        FOREIGN KEY (investor_id) REFERENCES investors(investor_id)
                        ON DELETE SET NULL
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                """
            )

            # Safe migration for existing predictions table (preserves all existing rows)
            cursor.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'predictions' AND COLUMN_NAME = 'investor_id'
                """,
                (DB_NAME,),
            )
            if cursor.fetchone()["cnt"] == 0:
                cursor.execute(
                    "ALTER TABLE predictions ADD COLUMN investor_id INT NULL AFTER user_id"
                )

            cursor.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM information_schema.STATISTICS
                WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'predictions' AND INDEX_NAME = 'idx_investor_id'
                """,
                (DB_NAME,),
            )
            if cursor.fetchone()["cnt"] == 0:
                cursor.execute(
                    "ALTER TABLE predictions ADD INDEX idx_investor_id (investor_id)"
                )

            cursor.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM information_schema.KEY_COLUMN_USAGE
                WHERE TABLE_SCHEMA = %s
                  AND TABLE_NAME = 'predictions'
                  AND COLUMN_NAME = 'investor_id'
                  AND REFERENCED_TABLE_NAME = 'investors'
                """,
                (DB_NAME,),
            )
            if cursor.fetchone()["cnt"] == 0:
                cursor.execute(
                    """
                    ALTER TABLE predictions
                    ADD CONSTRAINT fk_predictions_investor
                    FOREIGN KEY (investor_id) REFERENCES investors(investor_id)
                    ON DELETE SET NULL
                    """
                )


init_db()


# --- Request Schemas ---
class PredictionInput(BaseModel):
    role: str = "customer"
    user: str = "guest"
    date: str
    hour: int
    season: int
    temp: float
    humidity: float
    windspeed: float
    weather: int
    workingday: int


class PredictionUpdate(BaseModel):
    role: Optional[str] = None
    user: Optional[str] = None
    date: Optional[str] = None
    hour: Optional[int] = None
    season: Optional[int] = None
    temp: Optional[float] = None
    humidity: Optional[float] = None
    windspeed: Optional[float] = None
    weather: Optional[int] = None
    workingday: Optional[int] = None


class InvestorRegister(BaseModel):
    full_name: str
    email: str
    password: str
    confirm_password: str


class InvestorLogin(BaseModel):
    email: str
    password: str


# --- Investor Auth Helpers ---
def hash_password(password: str) -> str:
    """Hash a plain-text password using bcrypt."""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plain-text password against a stored bcrypt hash."""
    if len(password.encode("utf-8")) > 72:
        return False
    return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))


def format_investor(row: dict) -> dict:
    """Convert an investor row into a safe JSON dict without password_hash."""
    created_at = row.get("created_at")
    data = {
        "investor_id": int(row["investor_id"]),
        "full_name": row["full_name"],
        "email": row["email"],
        "created_at": created_at.isoformat() if isinstance(created_at, datetime) else str(created_at),
    }
    if "prediction_count" in row and row["prediction_count"] is not None:
        data["prediction_count"] = int(row["prediction_count"])
    return data


def get_optional_investor(request: Request) -> Optional[dict]:
    """Return the logged-in investor from the session, or None for guest customers."""
    investor_id = request.session.get("investor_id")
    if not investor_id:
        return None

    row = db_fetch_one(
        "SELECT investor_id, full_name, email FROM investors WHERE investor_id = %s",
        (investor_id,),
    )
    if not row:
        return None
    return {
        "investor_id": int(row["investor_id"]),
        "full_name": row["full_name"],
        "email": row["email"],
    }


def get_current_investor(request: Request) -> dict:
    """Require an authenticated investor from the signed session cookie."""
    investor_id = request.session.get("investor_id")
    if not investor_id:
        raise HTTPException(status_code=401, detail="Not authenticated")

    row = db_fetch_one(
        """
        SELECT i.investor_id, i.full_name, i.email, i.created_at,
               COUNT(p.id) AS prediction_count
        FROM investors i
        LEFT JOIN predictions p ON p.investor_id = i.investor_id
        WHERE i.investor_id = %s
        GROUP BY i.investor_id, i.full_name, i.email, i.created_at
        """,
        (investor_id,),
    )
    if not row:
        request.session.clear()
        raise HTTPException(status_code=401, detail="Session expired or investor not found")
    return format_investor(row)


# --- ML Prediction & Formatting Helpers ---
def validate_input(data: PredictionInput):
    """Validate prediction input values before running the model."""
    if not 0 <= data.hour <= 23:
        raise HTTPException(400, "hour must be 0-23")
    if data.season not in (1, 2, 3, 4):
        raise HTTPException(400, "season must be 1-4")
    if data.weather not in (1, 2, 3, 4):
        raise HTTPException(400, "weather must be 1-4")
    if data.workingday not in (0, 1):
        raise HTTPException(400, "workingday must be 0 or 1")
    if not 0 <= data.humidity <= 100:
        raise HTTPException(400, "humidity must be 0-100")
    if data.windspeed < 0:
        raise HTTPException(400, "windspeed must be >= 0")


def build_features(data: PredictionInput, working_day: int, hours) -> pd.DataFrame:
    """Convert input parameters into a DataFrame matching the trained model columns."""
    try:
        parsed_date = datetime.strptime(data.date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, "date must be YYYY-MM-DD")

    # hour.csv uses 0 = Sunday .. 6 = Saturday
    weekday = (parsed_date.weekday() + 1) % 7
    is_holiday = int(working_day == 0 and 1 <= weekday <= 5)

    rows = []
    for hour in hours:
        rows.append({
            "season": data.season,
            "mnth": parsed_date.month,
            "hr": hour,
            "holiday": is_holiday,
            "weekday": weekday,
            "workingday": working_day,
            "weathersit": data.weather,
            "temp": data.temp / 41,
            "hum": data.humidity / 100,
            "windspeed": data.windspeed / 67,
        })
    return pd.DataFrame(rows)[list(model.feature_names_in_)]


def predict_full_day(data: PredictionInput, working_day: int) -> list[int]:
    """Predict hourly bike rentals for all 24 hours of a day."""
    features = build_features(data, working_day, range(24))
    predictions = model.predict(features)
    return [max(0, round(float(val))) for val in predictions]


def run_prediction(data: PredictionInput) -> dict:
    """Validate input and calculate forecast, peak hour, quiet hour, and alternative day type."""
    validate_input(data)
    hourly = predict_full_day(data, data.workingday)

    alt_features = build_features(data, 1 - data.workingday, [data.hour])
    alt_predicted = max(0, round(float(model.predict(alt_features)[0])))

    peak_hour = hourly.index(max(hourly))
    low_hour = min(range(7, 22), key=lambda h: hourly[h])

    return {
        "predicted": hourly[data.hour],
        "hourly": hourly,
        "peak_hour": peak_hour,
        "low_hour": low_hour,
        "alt_predicted": alt_predicted,
    }


def format_row(row: dict) -> dict:
    """Convert a MySQL row dict into a clean JSON-serializable dictionary."""
    created = row["created"]
    date_val = row["date"]
    return {
        "id": int(row["id"]),
        "role": row["role"],
        "user": row["user_id"],
        "investor_id": int(row["investor_id"]) if row.get("investor_id") is not None else None,
        "investor_name": row.get("investor_name"),
        "date": date_val.isoformat() if hasattr(date_val, "isoformat") else str(date_val),
        "hour": int(row["hour"]),
        "season": int(row["season"]),
        "temp": float(row["temp"]),
        "humidity": float(row["humidity"]),
        "windspeed": float(row["windspeed"]),
        "weather": int(row["weather"]),
        "workingday": int(row["workingday"]),
        "predicted": int(row["predicted"]),
        "peak_hour": int(row["peak_hour"]),
        "low_hour": int(row["low_hour"]),
        "created": created.isoformat() if isinstance(created, datetime) else str(created),
    }


# --- Frontend Static Routes ---
@app.get("/")
def serve_index():
    return FileResponse(os.path.join(BASE_DIR, "index.html"), headers={"Cache-Control": "no-cache"})


@app.get("/app.js")
def serve_js():
    return FileResponse(
        os.path.join(BASE_DIR, "app.js"),
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/style.css")
def serve_css():
    return FileResponse(
        os.path.join(BASE_DIR, "style.css"),
        media_type="text/css",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/health")
def health():
    row = db_fetch_one("SELECT COUNT(*) AS cnt FROM predictions")
    return {"ok": True, "database": "mysql", "predictions": int(row["cnt"])}


# --- CRUD Endpoints for Predictions ---
@app.post("/predict")
def create_prediction(data: PredictionInput, request: Request):
    """CREATE: Run ML prediction and save role/investor_id from the authenticated session."""
    result = run_prediction(data)
    investor = get_optional_investor(request)
    if investor is not None:
        role = "investor"
        user_id = investor["email"]
        investor_id = investor["investor_id"]
    else:
        role = "customer"
        user_id = data.user
        investor_id = None

    created_at = datetime.now(timezone.utc).replace(tzinfo=None)

    with get_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO predictions (
                    role, user_id, investor_id, date, hour, season, temp, humidity, windspeed,
                    weather, workingday, predicted, peak_hour, low_hour, created
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    role, user_id, investor_id, data.date, data.hour, data.season,
                    data.temp, data.humidity, data.windspeed, data.weather,
                    data.workingday, result["predicted"], result["peak_hour"],
                    result["low_hour"], created_at,
                ),
            )
            new_id = cursor.lastrowid

    return {"id": new_id, "role": role, "investor_id": investor_id, **result}


@app.get("/predictions")
def list_predictions(
    user: Optional[str] = None,
    investor_id: Optional[int] = None,
    limit: int = 50,
    offset: int = 0,
):
    """READ: List saved predictions, optionally filtered by user or investor_id."""
    if not 1 <= limit <= 500:
        raise HTTPException(400, "limit must be 1-500")
    if offset < 0:
        raise HTTPException(400, "offset must be >= 0")

    base_sql = (
        "SELECT p.*, i.full_name AS investor_name "
        "FROM predictions p "
        "LEFT JOIN investors i ON p.investor_id = i.investor_id "
    )

    if investor_id is not None:
        rows = db_fetch_all(
            base_sql + "WHERE p.investor_id = %s ORDER BY p.created DESC, p.id DESC LIMIT %s OFFSET %s",
            (investor_id, limit, offset),
        )
    elif user is not None:
        rows = db_fetch_all(
            base_sql + "WHERE p.user_id = %s ORDER BY p.created DESC, p.id DESC LIMIT %s OFFSET %s",
            (user, limit, offset),
        )
    else:
        rows = db_fetch_all(
            base_sql + "ORDER BY p.created DESC, p.id DESC LIMIT %s OFFSET %s",
            (limit, offset),
        )
    return [format_row(row) for row in rows]


@app.get("/predictions/{prediction_id}")
def get_prediction(prediction_id: int):
    """READ: Get a single prediction record by its ID."""
    row = db_fetch_one(
        """
        SELECT p.*, i.full_name AS investor_name
        FROM predictions p
        LEFT JOIN investors i ON p.investor_id = i.investor_id
        WHERE p.id = %s
        """,
        (prediction_id,),
    )
    if not row:
        raise HTTPException(404, "Prediction not found")
    return format_row(row)


@app.put("/predictions/{prediction_id}")
def update_prediction(prediction_id: int, patch: PredictionUpdate):
    """UPDATE: Modify a saved prediction and recalculate its ML forecast."""
    existing = db_fetch_one("SELECT * FROM predictions WHERE id = %s", (prediction_id,))
    if not existing:
        raise HTTPException(404, "Prediction not found")

    # Merge existing DB values with only the fields provided in the request
    merged_fields = format_row(existing)
    merged_fields.update(patch.model_dump(exclude_unset=True))
    updated_input = PredictionInput(**merged_fields)
    result = run_prediction(updated_input)

    with get_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                UPDATE predictions
                SET role = %s, user_id = %s, date = %s, hour = %s, season = %s,
                    temp = %s, humidity = %s, windspeed = %s, weather = %s,
                    workingday = %s, predicted = %s, peak_hour = %s, low_hour = %s
                WHERE id = %s
                """,
                (
                    updated_input.role, updated_input.user, updated_input.date,
                    updated_input.hour, updated_input.season, updated_input.temp,
                    updated_input.humidity, updated_input.windspeed, updated_input.weather,
                    updated_input.workingday, result["predicted"], result["peak_hour"],
                    result["low_hour"], prediction_id,
                ),
            )

    updated_row = db_fetch_one(
        """
        SELECT p.*, i.full_name AS investor_name
        FROM predictions p
        LEFT JOIN investors i ON p.investor_id = i.investor_id
        WHERE p.id = %s
        """,
        (prediction_id,),
    )
    return {**format_row(updated_row), **result}


@app.delete("/predictions/{prediction_id}")
def delete_prediction(prediction_id: int):
    """DELETE: Remove a prediction record by its ID."""
    with get_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute("DELETE FROM predictions WHERE id = %s", (prediction_id,))
            if cursor.rowcount == 0:
                raise HTTPException(404, "Prediction not found")
    return {"deleted": True, "id": prediction_id}


# --- Best Time & Historical Insights ---
def quietest_window(hourly: list[int]) -> tuple[int, int]:
    """Find the quietest 3-hour window between 07:00 and 21:00."""
    best_start = min(range(7, 19), key=lambda start: sum(hourly[start:start + 3]))
    avg_rentals = round(sum(hourly[best_start:best_start + 3]) / 3)
    return best_start, avg_rentals


@app.get("/best-time")
def best_time(
    start: str,
    end: str,
    temp: float = 22,
    humidity: float = 60,
    windspeed: float = 12,
    weather: int = 1,
    season: int = 0,
):
    """Find the least crowded riding window across a 1 to 14 day range."""
    try:
        start_date = datetime.strptime(start, "%Y-%m-%d")
        end_date = datetime.strptime(end, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, "dates must be YYYY-MM-DD")

    if end_date < start_date or (end_date - start_date).days > 13:
        raise HTTPException(400, "pick a range of 1 to 14 days")
    if season not in (0, 1, 2, 3, 4):
        raise HTTPException(400, "season must be 0-4")
    if weather not in (1, 2, 3, 4):
        raise HTTPException(400, "weather must be 1-4")
    if not 0 <= humidity <= 100:
        raise HTTPException(400, "humidity must be 0-100")
    if windspeed < 0:
        raise HTTPException(400, "windspeed must be >= 0")

    days = []
    num_days = (end_date - start_date).days + 1
    for offset in range(num_days):
        current_date = start_date + timedelta(days=offset)
        is_working = int(current_date.weekday() < 5)
        day_input = PredictionInput(
            date=current_date.strftime("%Y-%m-%d"),
            hour=0,
            season=season or SEASON_BY_MONTH[current_date.month],
            temp=temp,
            humidity=humidity,
            windspeed=windspeed,
            weather=weather,
            workingday=is_working,
        )
        hourly = predict_full_day(day_input, is_working)
        win_start, win_avg = quietest_window(hourly)
        days.append({
            "date": day_input.date,
            "working": is_working,
            "total": sum(hourly),
            "start": win_start,
            "avg": win_avg,
            "peak": hourly.index(max(hourly)),
            "hourly": hourly,
        })

    best_day = min(days, key=lambda day: day["avg"])

    def summarize_day_type(working_flag: int):
        matching = [day["hourly"] for day in days if day["working"] == working_flag]
        if not matching:
            return None
        avg_curve = [round(sum(col) / len(matching)) for col in zip(*matching)]
        win_start, win_avg = quietest_window(avg_curve)
        return {"start": win_start, "avg": win_avg}

    return {
        "days": [{k: v for k, v in day.items() if k != "hourly"} for day in days],
        "best_day": {
            "date": best_day["date"],
            "working": best_day["working"],
            "start": best_day["start"],
            "avg": best_day["avg"],
        },
        "quiet": {
            "working": summarize_day_type(1),
            "off": summarize_day_type(0),
        },
    }


def load_history() -> pd.DataFrame:
    global history_cache
    if history_cache is None:
        history_cache = pd.read_csv(os.path.join(BASE_DIR, "hour.csv"))
    return history_cache


@app.get("/insights")
def insights():
    """Return historical bike rental statistics computed from hour.csv."""
    try:
        df = load_history()
    except FileNotFoundError:
        raise HTTPException(503, "hour.csv not found next to app.py")

    overall_mean = float(df.cnt.mean())
    season_by_year = df.groupby(["season", "yr"]).cnt.mean().unstack()
    daily_totals = df.groupby("dteday").cnt.sum()

    # Split temperature into 4 quartiles
    temps_c = df.temp * 41
    edges = temps_c.quantile([0, 0.25, 0.5, 0.75, 1]).tolist()
    quartiles = pd.cut(temps_c, edges, include_lowest=True, labels=False)
    temp_averages = df.groupby(quartiles).cnt.mean()

    def rounded_map(series):
        return {int(k): round(float(v), 1) for k, v in series.items()}

    total_rentals = int(df.cnt.sum())
    yr0_total = df[df.yr == 0].cnt.sum()
    yr1_total = df[df.yr == 1].cnt.sum()

    return {
        "total": total_rentals,
        "per_day": round(float(daily_totals.mean())),
        "mean": round(overall_mean, 1),
        "growth": round((yr1_total / yr0_total - 1) * 100, 1),
        "season": [
            {
                "id": int(s),
                "prev": round(float(season_by_year.loc[s, 0]), 1),
                "curr": round(float(season_by_year.loc[s, 1]), 1),
            }
            for s in season_by_year.index
        ],
        "weather": rounded_map(df.groupby("weathersit").cnt.mean()),
        "temp": [
            {
                "lo": round(edges[int(idx)], 1),
                "hi": round(edges[int(idx) + 1], 1),
                "avg": round(float(avg_val), 1),
                "impact": round((float(avg_val) / overall_mean - 1) * 100, 1),
            }
            for idx, avg_val in temp_averages.items()
        ],
        "month": rounded_map(df.groupby("mnth").cnt.mean()),
        "share": {
            int(k): round(float(v) / total_rentals * 100, 1)
            for k, v in df.groupby("workingday").cnt.sum().items()
        },
        "hours": {
            str(day_type): [
                round(float(val), 1)
                for val in df[df.workingday == day_type].groupby("hr").cnt.mean()
            ]
            for day_type in (0, 1)
        },
    }


# --- Dashboard Endpoints ---
def group_averages(column: str) -> list[dict]:
    if column not in ALLOWED_GROUP_COLUMNS:
        raise ValueError(f"Invalid group column: {column}")
    rows = db_fetch_all(
        f"SELECT `{column}` AS _id, AVG(predicted) AS avg, COUNT(*) AS n "
        f"FROM predictions GROUP BY `{column}` ORDER BY `{column}` ASC"
    )
    return [{"_id": int(r["_id"]), "avg": float(r["avg"]), "n": int(r["n"])} for r in rows]


def get_totals(user: Optional[str] = None) -> tuple[int, float]:
    if user is not None:
        row = db_fetch_one(
            "SELECT COUNT(*) AS n, COALESCE(AVG(predicted), 0) AS avg FROM predictions WHERE user_id = %s",
            (user,),
        )
    else:
        row = db_fetch_one(
            "SELECT COUNT(*) AS n, COALESCE(AVG(predicted), 0) AS avg FROM predictions"
        )
    return int(row["n"]), float(row["avg"])


@app.get("/dashboard/customer")
def customer_dashboard(user: str):
    count, avg = get_totals(user=user)
    rows = db_fetch_all(
        "SELECT * FROM predictions WHERE user_id = %s ORDER BY created DESC, id DESC LIMIT 10",
        (user,),
    )
    return {"count": count, "avg": avg, "recent": [format_row(r) for r in rows]}


@app.get("/dashboard/investor")
def investor_dashboard(investor: dict = Depends(get_current_investor)):
    total, avg = get_totals()
    rows = db_fetch_all(
        """
        SELECT p.*, i.full_name AS investor_name
        FROM predictions p
        LEFT JOIN investors i ON p.investor_id = i.investor_id
        ORDER BY p.created DESC, p.id DESC
        LIMIT 10
        """
    )
    return {
        "total": total,
        "avg": avg,
        "season": group_averages("season"),
        "weather": group_averages("weather"),
        "day": group_averages("workingday"),
        "hour": group_averages("hour"),
        "recent": [format_row(r) for r in rows],
    }


# --- Investor Authentication Endpoints ---
@app.post("/investor/register", status_code=201)
def register_investor(data: InvestorRegister):
    """Register a new investor account with a bcrypt-hashed password."""
    full_name = data.full_name.strip()
    email = data.email.strip().lower()

    if not full_name:
        raise HTTPException(status_code=400, detail="Full name is required")
    if len(full_name) > 100:
        raise HTTPException(status_code=400, detail="Full name must be 100 characters or fewer")
    if not EMAIL_RE.match(email) or len(email) > 150:
        raise HTTPException(status_code=400, detail="Please enter a valid email address")
    if len(data.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters")
    if len(data.password.encode("utf-8")) > 72:
        raise HTTPException(status_code=400, detail="Password must be 72 bytes or fewer")
    if data.password != data.confirm_password:
        raise HTTPException(status_code=400, detail="Passwords do not match")

    existing = db_fetch_one("SELECT investor_id FROM investors WHERE email = %s", (email,))
    if existing:
        raise HTTPException(status_code=400, detail="An account with this email already exists")

    password_hash = hash_password(data.password)
    try:
        with get_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO investors (full_name, email, password_hash) VALUES (%s, %s, %s)",
                    (full_name, email, password_hash),
                )
                new_id = cursor.lastrowid
    except pymysql.IntegrityError:
        raise HTTPException(status_code=400, detail="An account with this email already exists")

    row = db_fetch_one(
        "SELECT investor_id, full_name, email, created_at FROM investors WHERE investor_id = %s",
        (new_id,),
    )
    return {"message": "Registration successful", "investor": format_investor(row)}


@app.post("/investor/login")
def login_investor(data: InvestorLogin, request: Request):
    """Verify investor credentials and start a secure session."""
    email = data.email.strip().lower()
    if not email or not data.password:
        raise HTTPException(status_code=400, detail="Email and password are required")

    row = db_fetch_one(
        "SELECT investor_id, full_name, email, password_hash, created_at FROM investors WHERE email = %s",
        (email,),
    )
    if not row or not verify_password(data.password, row["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    request.session.clear()
    request.session["investor_id"] = int(row["investor_id"])
    return {"message": "Login successful", "investor": format_investor(row)}


@app.post("/investor/logout")
def logout_investor(request: Request):
    """Clear the current investor session."""
    request.session.clear()
    return {"message": "Logged out successfully"}


@app.get("/investor/profile")
def investor_profile(investor: dict = Depends(get_current_investor)):
    """Return the currently authenticated investor's profile."""
    return investor
