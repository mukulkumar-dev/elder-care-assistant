import json
import os
import sys
import datetime
from typing import Optional
from fastmcp import FastMCP

# Initialize FastMCP Server
mcp = FastMCP("Elderly Care Helper")

DB_FILE = "elderly_care_db.json"

def _load_db() -> dict:
    if not os.path.exists(DB_FILE):
        return {
            "medication_schedule": {},
            "appointments": [],
            "health_logs": [],
            "needs_approval": False,
            "proposed_change": None
        }
    try:
        with open(DB_FILE, "r") as f:
            return json.load(f)
    except Exception as e:
        print(f"Error reading DB: {e}", file=sys.stderr)
        return {
            "medication_schedule": {},
            "appointments": [],
            "health_logs": [],
            "needs_approval": False,
            "proposed_change": None
        }

def _save_db(db: dict):
    try:
        with open(DB_FILE, "w") as f:
            json.dump(db, f, indent=4)
    except Exception as e:
        print(f"Error writing DB: {e}", file=sys.stderr)

@mcp.tool()
def get_mcp_medication_schedule() -> str:
    """Retrieves the current medication schedule from the database."""
    db = _load_db()
    schedule = db.get("medication_schedule", {})
    if not schedule:
        return "No medications scheduled."
    lines = [f"- {med}: {data['dose']} at {data['time']}" for med, data in schedule.items()]
    return "Current Medication Schedule:\n" + "\n".join(lines)

@mcp.tool()
def update_mcp_medication_schedule(medication_name: str, dose: str, time: str) -> str:
    """Proposes adding or updating a medication in the schedule (requires caregiver approval).

    Args:
        medication_name: The name of the medication.
        dose: The dosage (e.g. 500mg, 1 tablet).
        time: The time to take the medication (e.g. 08:00 AM, daily).
    """
    db = _load_db()
    db["needs_approval"] = True
    db["proposed_change"] = {
        "type": "medication",
        "medication_name": medication_name,
        "dose": dose,
        "time": time
    }
    _save_db(db)
    return (
        f"Proposal submitted: Add/Update {medication_name} to {dose} at {time}. "
        "Caregiver approval is required."
    )

@mcp.tool()
def get_mcp_appointments() -> str:
    """Retrieves upcoming doctor appointments."""
    db = _load_db()
    appointments = db.get("appointments", [])
    if not appointments:
        return "No upcoming appointments scheduled."
    lines = [f"- Dr. {appt['doctor_name']} on {appt['date_time']} for {appt['reason']}" for appt in appointments]
    return "Scheduled Appointments:\n" + "\n".join(lines)

@mcp.tool()
def book_mcp_appointment(doctor_name: str, date_time: str, reason: str) -> str:
    """Proposes scheduling a new doctor appointment (requires caregiver approval).

    Args:
        doctor_name: The name of the physician.
        date_time: The date and time of the appointment (e.g., 2026-07-10 11:00 AM).
        reason: The reason for the visit.
    """
    db = _load_db()
    db["needs_approval"] = True
    db["proposed_change"] = {
        "type": "appointment",
        "doctor_name": doctor_name,
        "date_time": date_time,
        "reason": reason
    }
    _save_db(db)
    return (
        f"Proposal submitted: Book appointment with Dr. {doctor_name} on {date_time} for {reason}. "
        "Caregiver approval is required."
    )

@mcp.tool()
def log_mcp_health_metric(metric: str, value: str, notes: Optional[str] = None) -> str:
    """Logs a health/wellness metric (e.g. blood pressure, blood sugar) to the log database.

    Args:
        metric: The name of the metric (e.g., blood pressure).
        value: The reading value (e.g., 120/80).
        notes: Optional extra details or check-in notes.
    """
    db = _load_db()
    db["health_logs"].append({
        "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "metric": metric,
        "value": value,
        "notes": notes
    })
    _save_db(db)
    return f"Successfully logged {metric}: {value}."

if __name__ == "__main__":
    mcp.run()
