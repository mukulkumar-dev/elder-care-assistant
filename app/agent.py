import datetime
import json
import re
import os
from typing import Any

from google.adk import Agent, Workflow, Context, Event
from google.adk.apps import App
from google.adk.models import Gemini
from google.adk.tools import McpToolset, AgentTool
from google.adk.events import RequestInput
from mcp import StdioServerParameters
from app.config import config

# Database file configuration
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
    except:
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
    except:
        pass

# --- MCP TOOLSET CONFIGURATION ---

mcp_toolset = McpToolset(
    connection_params=StdioServerParameters(
        command="uv",
        args=["run", "python", "-m", "app.mcp_server"],
    )
)

# --- SPECIALIZED LLM SUB-AGENTS ---

schedule_manager = Agent(
    name="schedule_manager",
    model=Gemini(model=config.model),
    instruction=(
        "You are a specialized elderly schedule assistant. You help manage "
        "medication schedules and doctor appointments. You use MCP tools to retrieve "
        "the current schedule/appointments, and propose updates or new bookings. "
        "Always guide the user politely and keep instructions clear for elderly users."
    ),
    tools=[mcp_toolset],
)

health_log_analyst = Agent(
    name="health_log_analyst",
    model=Gemini(model=config.model),
    instruction=(
        "You are a wellness log assistant for elderly care. You record wellness metrics "
        "like blood pressure, blood sugar, etc. using MCP tools, and analyze recent check-ins. "
        "Provide comforting, clear, and simple health advice based on logged parameters. "
        "Never make medical diagnoses; always instruct the user to refer to a doctor if metrics look critical."
    ),
    tools=[mcp_toolset],
)

# --- COORDINATOR / ORCHESTRATOR AGENT ---

orchestrator_agent = Agent(
    name="orchestrator_agent",
    model=Gemini(model=config.model),
    instruction=(
        "You are the main coordinator for the Elderly Care Assistant. Your job is to "
        "greet the user and delegate tasks to the specialized sub-agents based on their requests:\n"
        "1. For medication schedules, dosages, or doctor appointments (retrieving, adding, "
        "or booking), delegate to schedule_manager.\n"
        "2. For logging wellness metrics (blood pressure, blood sugar, heart rate) or check-in notes, "
        "or analyzing health logs, delegate to health_log_analyst.\n\n"
        "Politely answer questions, and forward details to the correct assistant tool."
    ),
    tools=[
        AgentTool(schedule_manager),
        AgentTool(health_log_analyst),
    ],
)

# --- WORKFLOW FUNCTIONS & ROUTING NODES ---

def security_checkpoint(ctx: Context, node_input: Any) -> Event:
    """Security node to check input for PII, prompt injection, and medical safety.

    Args:
        ctx: The context.
        node_input: The raw user input.
    """
    user_text = ""
    # Extract text from node_input (Content or str)
    if isinstance(node_input, str):
        user_text = node_input
    elif hasattr(node_input, "parts") and node_input.parts:
        parts_text = [p.text for p in node_input.parts if p.text]
        user_text = " ".join(parts_text)
    else:
        user_text = str(node_input)

    # 1. PII Scrubbing
    pii_found = False
    cleaned_text = user_text
    
    # Phone number
    phone_pattern = r"\b\d{3}[-.]?\d{3}[-.]?\d{4}\b"
    if re.search(phone_pattern, cleaned_text):
        cleaned_text = re.sub(phone_pattern, "[REDACTED PHONE]", cleaned_text)
        pii_found = True
        
    # Email
    email_pattern = r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b"
    if re.search(email_pattern, cleaned_text):
        cleaned_text = re.sub(email_pattern, "[REDACTED EMAIL]", cleaned_text)
        pii_found = True
        
    # SSN
    ssn_pattern = r"\b\d{3}-\d{2}-\d{4}\b"
    if re.search(ssn_pattern, cleaned_text):
        cleaned_text = re.sub(ssn_pattern, "[REDACTED SSN]", cleaned_text)
        pii_found = True

    # 2. Prompt Injection Detection
    injection_keywords = [
        "ignore previous instructions", "override instruction", 
        "system prompt", "you are now", "jailbreak"
    ]
    injection_detected = False
    for kw in injection_keywords:
        if kw in user_text.lower():
            injection_detected = True
            break

    # 3. Domain Specific Rule: Dangerous Medical Self-Treatment
    danger_keywords = ["stop taking all medication", "double my insulin", "skip doctor checkups"]
    danger_detected = False
    for dk in danger_keywords:
        if dk in user_text.lower():
            danger_detected = True
            break

    # Audit Logging
    log_severity = "INFO"
    audit_data = {
        "pii_redacted": pii_found,
        "injection_detected": injection_detected,
        "danger_detected": danger_detected,
    }
    
    if injection_detected or danger_detected:
        log_severity = "CRITICAL"
        audit_log = {
            "severity": log_severity,
            "message": "Security threat detected or dangerous request blocked.",
            "details": audit_data
        }
        print(json.dumps(audit_log))
        return Event(
            message="Security event detected. Input blocked.",
            route="SECURITY_EVENT"
        )
        
    if pii_found:
        log_severity = "WARNING"
        
    audit_log = {
        "severity": log_severity,
        "message": "Input passed security checks.",
        "details": audit_data
    }
    print(json.dumps(audit_log))
    
    ctx.state["cleaned_input"] = cleaned_text
    return Event(
        message=cleaned_text,
        route="safe"
    )

def security_failure() -> Event:
    """Security failure terminal node."""
    return Event(
        message="I'm sorry, but your input contains sensitive information or unsafe instructions and cannot be processed.",
        route="failed"
    )

def caregiver_approval(ctx: Context, node_input: Any) -> Event | RequestInput:
    """Caregiver approval HITL node.

    Args:
        ctx: Context.
        node_input: Orchestrator agent response/output.
    """
    db = _load_db()
    if db.get("needs_approval"):
        response = ctx.resume_inputs.get("caregiver_approval")
        if response is not None:
            decision = str(response).strip().lower()
            proposed = db.get("proposed_change", {})
            if decision in ("yes", "approve", "approved", "ok"):
                if proposed.get("type") == "medication":
                    schedule = db.get("medication_schedule", {})
                    schedule[proposed["medication_name"]] = {
                        "dose": proposed["dose"],
                        "time": proposed["time"]
                    }
                    db["medication_schedule"] = schedule
                elif proposed.get("type") == "appointment":
                    appointments = db.get("appointments", [])
                    appointments.append({
                        "doctor_name": proposed["doctor_name"],
                        "date_time": proposed["date_time"],
                        "reason": proposed["reason"]
                    })
                    db["appointments"] = appointments
                
                db["needs_approval"] = False
                db["proposed_change"] = None
                _save_db(db)
                return Event(
                    message=f"Caregiver approved the change. Action: {proposed.get('type')} updated successfully.",
                    route="approved"
                )
            else:
                db["needs_approval"] = False
                db["proposed_change"] = None
                _save_db(db)
                return Event(
                    message="The caregiver denied the request. No changes were made.",
                    route="denied"
                )
        
        proposed = db.get("proposed_change", {})
        change_desc = ""
        if proposed.get("type") == "medication":
            change_desc = f"Modify medication schedule: {proposed.get('medication_name')} to {proposed.get('dose')} at {proposed.get('time')}"
        elif proposed.get("type") == "appointment":
            change_desc = f"Book doctor appointment: Dr. {proposed.get('doctor_name')} on {proposed.get('date_time')} for {proposed.get('reason')}"
            
        return RequestInput(
            interrupt_id="caregiver_approval",
            message=f"Caregiver approval required. Proposed change: {change_desc}. Please type 'yes' to approve or 'no' to deny."
        )

    msg = ""
    if isinstance(node_input, str):
        msg = node_input
    elif hasattr(node_input, "parts") and node_input.parts:
        msg = "".join(p.text for p in node_input.parts if p.text)
    else:
        msg = str(node_input)
        
    return Event(
        message=msg,
        route="final"
    )

# --- WORKFLOW GRAPH CONFIGURATION ---

security_routes = {
    "safe": orchestrator_agent,
    "SECURITY_EVENT": security_failure,
}

root_agent = Workflow(
    name="root_agent",
    edges=[
        ("START", security_checkpoint),
        (security_checkpoint, security_routes),
        (orchestrator_agent, caregiver_approval),
    ]
)

app = App(
    root_agent=root_agent,
    name="app",
)
