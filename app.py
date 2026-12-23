"""
TailorBooking — Cloud-Based Tailoring Appointment, Order Management,
and Delivery Scheduling System using Flask, Amazon DynamoDB, Amazon SNS,
AWS IAM Roles (EC2 Instance Profile), and Boto3.

All backend application logic is intentionally contained in this single module.
Never hardcode AWS credentials; Boto3 uses the default credential provider chain.
"""

from __future__ import annotations

import copy
import datetime as dt
import functools
import json
import logging
import os
import re
import secrets
import tempfile
import threading
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from flask import (
    Flask,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

try:
    import boto3
    from botocore.config import Config as BotoConfig
    from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

    BOTO3_AVAILABLE = True
except ImportError:  # pragma: no cover
    boto3 = None  # type: ignore
    BotoConfig = None  # type: ignore
    BotoCoreError = Exception  # type: ignore
    ClientError = Exception  # type: ignore
    NoCredentialsError = Exception  # type: ignore
    BOTO3_AVAILABLE = False

# ---------------------------------------------------------------------------
# Logging & Configuration
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] TailorBooking: %(message)s",
)
logger = logging.getLogger("tailorbooking")

BASE_DIR = Path(__file__).resolve().parent
if os.environ.get("VERCEL"):
    INSTANCE_DIR = Path("/tmp") / "tailorbooking_instance"
else:
    INSTANCE_DIR = BASE_DIR / "instance"
try:
    INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
except OSError:
    INSTANCE_DIR = Path("/tmp") / "tailorbooking_instance"
    INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
LOCAL_DATA_FILE = INSTANCE_DIR / "demo_data.json"

AWS_REGION = os.environ.get("AWS_REGION", "ap-south-1")
SNS_TOPIC_ARN = os.environ.get("SNS_TOPIC_ARN", "").strip()
REQUESTED_MODE = os.environ.get("APP_MODE", "auto").strip().lower()

TABLE_CONFIG: Dict[str, Dict[str, Optional[str]]] = {
    "users": {
        "name": os.environ.get("DDB_USERS_TABLE", "TailorUsers"),
        "pk": "user_id",
        "sk": None,
    },
    "services": {
        "name": os.environ.get("DDB_SERVICES_TABLE", "TailorServices"),
        "pk": "service_id",
        "sk": None,
    },
    "appointments": {
        "name": os.environ.get("DDB_APPOINTMENTS_TABLE", "TailorAppointments"),
        "pk": "appointment_id",
        "sk": "scheduled_date",
    },
    "measurements": {
        "name": os.environ.get("DDB_MEASUREMENTS_TABLE", "TailorMeasurements"),
        "pk": "customer_id",
        "sk": "profile_id",
    },
    "orders": {
        "name": os.environ.get("DDB_ORDERS_TABLE", "TailorOrders"),
        "pk": "order_id",
        "sk": "created_at",
    },
    "deliveries": {
        "name": os.environ.get("DDB_DELIVERIES_TABLE", "TailorDeliveries"),
        "pk": "delivery_id",
        "sk": "delivery_date",
    },
    "notifications": {
        "name": os.environ.get("DDB_NOTIFICATIONS_TABLE", "TailorNotifications"),
        "pk": "notification_id",
        "sk": "created_at",
    },
}

# Domain Constants
ORDER_STAGES: List[str] = [
    "Order Placed",
    "Fabric Cut",
    "Stitching",
    "First Fitting",
    "Finishing",
    "Ready",
    "Out for Delivery",
    "Delivered",
]
ORDER_STATUS_ALL = ORDER_STAGES + ["Cancelled"]
APPOINTMENT_STATUSES = ["Pending", "Confirmed", "Completed", "Cancelled"]
DELIVERY_STATUSES = ["Scheduled", "Picked Up", "In Transit", "Delivered", "Cancelled"]
DELIVERY_TYPES = [
    "White-Glove Atelier Courier",
    "Standard Garment Courier",
    "In-Atelier Pickup",
]
TIME_SLOTS = [
    "10:00 AM",
    "11:30 AM",
    "01:00 PM",
    "02:30 PM",
    "04:00 PM",
    "05:30 PM",
]
DELIVERY_WINDOWS = [
    "09:00 AM - 12:00 PM",
    "12:00 PM - 03:00 PM",
    "03:00 PM - 06:00 PM",
    "06:00 PM - 09:00 PM",
]

TAILORS: List[Dict[str, Any]] = [
    {
        "tailor_id": "tlr-001",
        "name": "Vikramaditya Rao",
        "title": "Master Savile Cutter",
        "specialty": "Bespoke Suits & Overcoats",
        "experience_years": 19,
        "rating": 4.9,
        "bio": "Trained in classic canvas construction and structured shoulders, crafting garments for business leaders and ceremonies.",
        "languages": ["English", "Hindi", "Kannada"],
        "initials": "VR",
    },
    {
        "tailor_id": "tlr-002",
        "name": "Meera Kulkarni",
        "title": "Couture & Bridal Director",
        "specialty": "Occasion Wear & Evening Gowns",
        "experience_years": 15,
        "rating": 4.9,
        "bio": "Specializes in hand-draped silk gowns, embroidered sherwanis, and heirloom ceremonial tailoring with impeccable poise.",
        "languages": ["English", "Hindi", "Marathi"],
        "initials": "MK",
    },
    {
        "tailor_id": "tlr-003",
        "name": "Arjun Nair",
        "title": "Senior Shirtmaker & Pattern Lead",
        "specialty": "Shirts, Trousers & Alterations",
        "experience_years": 12,
        "rating": 4.8,
        "bio": "Obsessed with collar roll, clean trouser drape, and surgical garment alterations that refresh existing wardrobes.",
        "languages": ["English", "Malayalam", "Tamil"],
        "initials": "AN",
    },
]

# ---------------------------------------------------------------------------
# Serialization & Validation Helpers
# ---------------------------------------------------------------------------


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def today_str(offset_days: int = 0) -> str:
    return (dt.date.today() + dt.timedelta(days=offset_days)).isoformat()


def to_dynamodb_safe(obj: Any) -> Any:
    """Recursively convert floats to Decimal for DynamoDB."""
    if isinstance(obj, float):
        return Decimal(str(round(obj, 2)))
    if isinstance(obj, dict):
        return {k: to_dynamodb_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [to_dynamodb_safe(v) for v in obj]
    return obj


def from_dynamodb_safe(obj: Any) -> Any:
    """Recursively convert Decimals back to int/float for JSON serialization."""
    if isinstance(obj, Decimal):
        return int(obj) if obj % 1 == 0 else float(obj)
    if isinstance(obj, dict):
        return {k: from_dynamodb_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [from_dynamodb_safe(v) for v in obj]
    return obj


def sanitize_user(user: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in user.items() if k != "password_hash"}


def is_valid_email(email: str) -> bool:
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email.strip()))


def is_valid_date(date_str: str) -> bool:
    try:
        dt.date.fromisoformat(date_str)
        return True
    except (ValueError, TypeError):
        return False


def generate_order_code() -> str:
    year = dt.date.today().year
    return f"TB-{year}-{secrets.randbelow(8999) + 1000}"


def generate_tracking_code() -> str:
    year = dt.date.today().year
    return f"TBD-{year}-{secrets.randbelow(8999) + 1000}"


def tailor_lookup(tailor_id: str) -> Optional[Dict[str, Any]]:
    for t in TAILORS:
        if t["tailor_id"] == tailor_id:
            return t
    return None


def safe_float(val: Any, field: str, min_val: float = 0.0, max_val: float = 500.0) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a valid number.")
    if num < min_val or num > max_val:
        raise ValueError(f"{field} must be between {min_val} and {max_val}.")
    return round(num, 2)


# ---------------------------------------------------------------------------
# Realistic Seed Data for Local Demo Mode (and optional DynamoDB bootstrap)
# ---------------------------------------------------------------------------


def build_seed_data() -> Dict[str, List[Dict[str, Any]]]:
    d_minus_12 = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=12)).replace(microsecond=0).isoformat()
    d_minus_8 = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=8)).replace(microsecond=0).isoformat()
    d_minus_5 = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=5)).replace(microsecond=0).isoformat()
    d_minus_2 = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)).replace(microsecond=0).isoformat()
    d_minus_1 = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)).replace(microsecond=0).isoformat()

    users = [
        {
            "user_id": "usr-admin-01",
            "name": "Vikramaditya Rao",
            "email": "admin@tailorbooking.in",
            "phone": "+91 98450 11223",
            "address": "14 Lavelle Road, Heritage Atelier, Bengaluru 560001",
            "role": "admin",
            "password_hash": generate_password_hash("Atelier@123"),
            "created_at": d_minus_12,
        },
        {
            "user_id": "usr-cust-01",
            "name": "Ananya Deshmukh",
            "email": "ananya@example.com",
            "phone": "+91 98201 44556",
            "address": "402 Indiranagar 12th Main, Bengaluru 560038",
            "role": "customer",
            "password_hash": generate_password_hash("Tailor@123"),
            "created_at": d_minus_12,
        },
        {
            "user_id": "usr-cust-02",
            "name": "Rohan Malhotra",
            "email": "rohan@example.com",
            "phone": "+91 98111 77889",
            "address": "18 Sadashivanagar Enclave, Bengaluru 560080",
            "role": "customer",
            "password_hash": generate_password_hash("Tailor@123"),
            "created_at": d_minus_8,
        },
    ]

    services = [
        {
            "service_id": "srv-001",
            "name": "Full-Canvas Three-Piece Suit",
            "category": "Bespoke Suits",
            "description": "Hand-basted wool suit with floating horsehair canvas, custom horn buttons, silk lining, and two private fittings.",
            "base_price": 28500,
            "duration_days": 14,
            "fittings_included": 2,
            "fabric_options": ["Super 130s Charcoal Wool", "Midnight Navy Worsted", "Warm Slate Glen Check", "Espresso Flannel"],
            "image": "/static/images/service_suit.jpg",
            "popular": True,
        },
        {
            "service_id": "srv-002",
            "name": "Tailored Two-Piece Business Suit",
            "category": "Bespoke Suits",
            "description": "Half-canvas modern silhouette cut for effortless travel and boardroom presence with breathable Bemberg lining.",
            "base_price": 19500,
            "duration_days": 10,
            "fittings_included": 1,
            "fabric_options": ["Navy Tropical Wool", "Graphite Twill", "Stone Linen-Wool Blend"],
            "image": "/static/images/service_suit.jpg",
            "popular": False,
        },
        {
            "service_id": "srv-003",
            "name": "Royal Embroidered Sherwani",
            "category": "Occasion & Ethnic",
            "description": "Heirloom ivory or champagne raw silk sherwani finished with delicate antique gold zardosi motif embroidery.",
            "base_price": 42000,
            "duration_days": 21,
            "fittings_included": 2,
            "fabric_options": ["Ivory Raw Silk", "Champagne Mulberry Silk", "Antique Gold Tissue", "Deep Forest Velvet"],
            "image": "/static/images/service_ethnic.jpg",
            "popular": True,
        },
        {
            "service_id": "srv-004",
            "name": "Champagne Silk Evening Gown",
            "category": "Occasion & Ethnic",
            "description": "Custom-draped couture evening gown crafted on your personal body block with hand-rolled hems and concealed corsetry.",
            "base_price": 34000,
            "duration_days": 18,
            "fittings_included": 2,
            "fabric_options": ["Champagne Duchess Satin", "Pearl Liquid Silk", "Sage Organza Overlay", "Obsidian Crepe"],
            "image": "/static/images/service_gown.jpg",
            "popular": True,
        },
        {
            "service_id": "srv-005",
            "name": "Bespoke Egyptian Cotton Shirt",
            "category": "Shirts & Trousers",
            "description": "Two-ply 120s poplin or Oxford dress shirt with mother-of-pearl buttons, single-needle stitching, and choice of collar roll.",
            "base_price": 4200,
            "duration_days": 5,
            "fittings_included": 1,
            "fabric_options": ["Crisp White Poplin", "Sky Blue Royal Oxford", "Pale Linen Chambray", "Fine Bengal Stripe"],
            "image": "/static/images/service_shirt.jpg",
            "popular": True,
        },
        {
            "service_id": "srv-006",
            "name": "Pleated Tailored Trousers",
            "category": "Shirts & Trousers",
            "description": "High-rise side-tab trousers tailored for clean drape, extended waistband closure, and cuffed or plain hems.",
            "base_price": 5800,
            "duration_days": 6,
            "fittings_included": 1,
            "fabric_options": ["Charcoal Cavalry Twill", "Sandstone Irish Linen", "Olive Cotton Gabardine", "Navy Fresco Wool"],
            "image": "/static/images/service_shirt.jpg",
            "popular": False,
        },
        {
            "service_id": "srv-007",
            "name": "Precision Suit Restyling & Tapering",
            "category": "Alterations",
            "description": "Master shoulder adjustment, sleeve pitch tuning, waist suppression, and trouser tapering for existing luxury jackets.",
            "base_price": 2400,
            "duration_days": 3,
            "fittings_included": 1,
            "fabric_options": ["Client Garment — Original Trim", "Silk Lining Refresh (+₹900)"],
            "image": "/static/images/service_alteration.jpg",
            "popular": True,
        },
        {
            "service_id": "srv-008",
            "name": "Bridal & Festive Fit Perfection",
            "category": "Alterations",
            "description": "Delicate resizing, blouse dart refinement, hemline leveling, and concealed closure upgrades for ceremonial wear.",
            "base_price": 1900,
            "duration_days": 4,
            "fittings_included": 1,
            "fabric_options": ["Client Garment — Invisible Finish", "Hand-Heirloom Padding Upgrade"],
            "image": "/static/images/service_alteration.jpg",
            "popular": False,
        },
    ]

    measurements = [
        {
            "customer_id": "usr-cust-01",
            "profile_id": "msr-001",
            "label": "Ananya — Formal Couture",
            "unit": "inches",
            "chest": 34.5,
            "waist": 27.0,
            "hip": 37.5,
            "shoulder": 15.0,
            "sleeve": 22.5,
            "neck": 13.5,
            "inseam": 29.5,
            "outseam": 39.0,
            "jacket_length": 25.0,
            "posture_notes": "Balanced shoulders, prefers clean tailored waist with subtle breathing room.",
            "updated_at": d_minus_5,
        },
        {
            "customer_id": "usr-cust-02",
            "profile_id": "msr-002",
            "label": "Rohan — Bespoke Suit Block",
            "unit": "inches",
            "chest": 40.5,
            "waist": 33.5,
            "hip": 40.0,
            "shoulder": 18.2,
            "sleeve": 25.0,
            "neck": 15.8,
            "inseam": 30.5,
            "outseam": 40.5,
            "jacket_length": 29.8,
            "posture_notes": "Slightly forward right shoulder; prefers 1.75-inch trouser cuffs and high rise.",
            "updated_at": d_minus_8,
        },
        {
            "customer_id": "usr-cust-02",
            "profile_id": "msr-003",
            "label": "Rohan — Festive Sherwani",
            "unit": "inches",
            "chest": 41.0,
            "waist": 34.0,
            "hip": 40.5,
            "shoulder": 18.4,
            "sleeve": 25.2,
            "neck": 16.0,
            "inseam": 30.5,
            "outseam": 40.5,
            "jacket_length": 39.5,
            "posture_notes": "Extra ease around chest for silk kurta layering underneath.",
            "updated_at": d_minus_2,
        },
    ]

    appointments = [
        {
            "appointment_id": "apt-1001",
            "scheduled_date": today_str(1),
            "time_slot": "11:30 AM",
            "customer_id": "usr-cust-01",
            "customer_name": "Ananya Deshmukh",
            "customer_email": "ananya@example.com",
            "customer_phone": "+91 98201 44556",
            "service_id": "srv-004",
            "service_name": "Champagne Silk Evening Gown",
            "tailor_id": "tlr-002",
            "tailor_name": "Meera Kulkarni",
            "visit_type": "In-Atelier",
            "address": "14 Lavelle Road, Heritage Atelier, Bengaluru",
            "status": "Confirmed",
            "notes": "First draping and hemline pin fitting for reception evening.",
            "created_at": d_minus_5,
        },
        {
            "appointment_id": "apt-1002",
            "scheduled_date": today_str(2),
            "time_slot": "04:00 PM",
            "customer_id": "usr-cust-02",
            "customer_name": "Rohan Malhotra",
            "customer_email": "rohan@example.com",
            "customer_phone": "+91 98111 77889",
            "service_id": "srv-001",
            "service_name": "Full-Canvas Three-Piece Suit",
            "tailor_id": "tlr-001",
            "tailor_name": "Vikramaditya Rao",
            "visit_type": "Doorstep Home Visit",
            "address": "18 Sadashivanagar Enclave, Bengaluru 560080",
            "status": "Confirmed",
            "notes": "Bringing charcoal and glen check swatch books for lapel selection.",
            "created_at": d_minus_2,
        },
        {
            "appointment_id": "apt-1003",
            "scheduled_date": today_str(4),
            "time_slot": "10:00 AM",
            "customer_id": "usr-cust-01",
            "customer_name": "Ananya Deshmukh",
            "customer_email": "ananya@example.com",
            "customer_phone": "+91 98201 44556",
            "service_id": "srv-005",
            "service_name": "Bespoke Egyptian Cotton Shirt",
            "tailor_id": "tlr-003",
            "tailor_name": "Arjun Nair",
            "visit_type": "In-Atelier",
            "address": "14 Lavelle Road, Heritage Atelier, Bengaluru",
            "status": "Pending",
            "notes": "Looking at crisp white poplin and sky blue Oxford options.",
            "created_at": d_minus_1,
        },
    ]

    orders = [
        {
            "order_id": "ord-2001",
            "created_at": d_minus_12,
            "order_code": "TB-2026-1041",
            "customer_id": "usr-cust-02",
            "customer_name": "Rohan Malhotra",
            "customer_email": "rohan@example.com",
            "service_id": "srv-001",
            "service_name": "Full-Canvas Three-Piece Suit",
            "tailor_id": "tlr-001",
            "tailor_name": "Vikramaditya Rao",
            "fabric": "Super 130s Charcoal Wool",
            "measurement_profile_id": "msr-002",
            "measurement_label": "Rohan — Bespoke Suit Block",
            "style_prefs": "Peak lapel, double vent, ticket pocket, working horn cuff buttons.",
            "price": 28500,
            "status": "Ready",
            "estimated_ready_date": today_str(0),
            "stage_history": [
                {"stage": "Order Placed", "timestamp": d_minus_12, "note": "Deposit confirmed and fabric reserved."},
                {"stage": "Fabric Cut", "timestamp": d_minus_8, "note": "Master pattern drafted by Vikramaditya Rao."},
                {"stage": "Stitching", "timestamp": d_minus_5, "note": "Horsehair canvas pad-stitched."},
                {"stage": "First Fitting", "timestamp": d_minus_2, "note": "Shoulder pitch approved; minor waist nip noted."},
                {"stage": "Ready", "timestamp": d_minus_1, "note": "Final steam press and quality check passed."},
            ],
        },
        {
            "order_id": "ord-2002",
            "created_at": d_minus_8,
            "order_code": "TB-2026-1042",
            "customer_id": "usr-cust-01",
            "customer_name": "Ananya Deshmukh",
            "customer_email": "ananya@example.com",
            "service_id": "srv-004",
            "service_name": "Champagne Silk Evening Gown",
            "tailor_id": "tlr-002",
            "tailor_name": "Meera Kulkarni",
            "fabric": "Champagne Duchess Satin",
            "measurement_profile_id": "msr-001",
            "measurement_label": "Ananya — Formal Couture",
            "style_prefs": "Soft draped bodice, concealed side zip, floor-grazing hem.",
            "price": 34000,
            "status": "First Fitting",
            "estimated_ready_date": today_str(6),
            "stage_history": [
                {"stage": "Order Placed", "timestamp": d_minus_8, "note": "Duchess satin yardage allocated."},
                {"stage": "Fabric Cut", "timestamp": d_minus_5, "note": "Bias drape panels cut on oak table."},
                {"stage": "Stitching", "timestamp": d_minus_2, "note": "Bodice boning completed."},
                {"stage": "First Fitting", "timestamp": d_minus_1, "note": "Scheduled for client pin fitting."},
            ],
        },
        {
            "order_id": "ord-2003",
            "created_at": d_minus_5,
            "order_code": "TB-2026-1043",
            "customer_id": "usr-cust-02",
            "customer_name": "Rohan Malhotra",
            "customer_email": "rohan@example.com",
            "service_id": "srv-003",
            "service_name": "Royal Embroidered Sherwani",
            "tailor_id": "tlr-002",
            "tailor_name": "Meera Kulkarni",
            "fabric": "Ivory Raw Silk",
            "measurement_profile_id": "msr-003",
            "measurement_label": "Rohan — Festive Sherwani",
            "style_prefs": "Bandhgala collar, antique brass buttons, tonal zardosi cuffs.",
            "price": 42000,
            "status": "Stitching",
            "estimated_ready_date": today_str(12),
            "stage_history": [
                {"stage": "Order Placed", "timestamp": d_minus_5, "note": "Embroidery swatch approved."},
                {"stage": "Fabric Cut", "timestamp": d_minus_2, "note": "Front panels dispatched to zardosi karigar."},
                {"stage": "Stitching", "timestamp": d_minus_1, "note": "Joining silk lining and collar construction."},
            ],
        },
        {
            "order_id": "ord-2004",
            "created_at": d_minus_2,
            "order_code": "TB-2026-1044",
            "customer_id": "usr-cust-01",
            "customer_name": "Ananya Deshmukh",
            "customer_email": "ananya@example.com",
            "service_id": "srv-005",
            "service_name": "Bespoke Egyptian Cotton Shirt",
            "tailor_id": "tlr-003",
            "tailor_name": "Arjun Nair",
            "fabric": "Crisp White Poplin",
            "measurement_profile_id": "msr-001",
            "measurement_label": "Ananya — Formal Couture",
            "style_prefs": "Spread collar, French cuffs, tonal monogram on left cuff.",
            "price": 4200,
            "status": "Out for Delivery",
            "estimated_ready_date": today_str(0),
            "stage_history": [
                {"stage": "Order Placed", "timestamp": d_minus_2, "note": "Poplin cloth inspected."},
                {"stage": "Finishing", "timestamp": d_minus_1, "note": "Mother-of-pearl buttons stitched."},
                {"stage": "Out for Delivery", "timestamp": now_iso(), "note": "Handed to White-Glove Atelier Courier."},
            ],
        },
    ]

    deliveries = [
        {
            "delivery_id": "del-3001",
            "delivery_date": today_str(0),
            "order_id": "ord-2004",
            "order_code": "TB-2026-1044",
            "customer_id": "usr-cust-01",
            "customer_name": "Ananya Deshmukh",
            "delivery_type": "White-Glove Atelier Courier",
            "time_window": "03:00 PM - 06:00 PM",
            "address": "402 Indiranagar 12th Main, Bengaluru 560038",
            "courier_name": "Karthik S. (Atelier Concierge)",
            "tracking_code": "TBD-2026-4812",
            "status": "In Transit",
            "instructions": "Deliver in linen garment box; call reception on arrival.",
            "created_at": d_minus_1,
        },
        {
            "delivery_id": "del-3002",
            "delivery_date": today_str(1),
            "order_id": "ord-2001",
            "order_code": "TB-2026-1041",
            "customer_id": "usr-cust-02",
            "customer_name": "Rohan Malhotra",
            "delivery_type": "White-Glove Atelier Courier",
            "time_window": "12:00 PM - 03:00 PM",
            "address": "18 Sadashivanagar Enclave, Bengaluru 560080",
            "courier_name": "Unassigned",
            "tracking_code": "TBD-2026-4890",
            "status": "Scheduled",
            "instructions": "Canvas suit bag with wooden cedar hanger requested.",
            "created_at": d_minus_1,
        },
    ]

    notifications = [
        {
            "notification_id": "ntf-001",
            "created_at": d_minus_5,
            "event_type": "APPOINTMENT_BOOKED",
            "subject": "TailorBooking Appointment Confirmed — apt-1001",
            "recipient": "ananya@example.com",
            "message": "Your In-Atelier fitting for Champagne Silk Evening Gown with Meera Kulkarni is confirmed for " + today_str(1) + " at 11:30 AM.",
            "topic_arn": SNS_TOPIC_ARN or "arn:aws:sns:ap-south-1:local-demo:TailorBookingNotifications",
            "sns_message_id": "local-sns-seed-0001",
            "delivery_mode": "local_simulated",
        },
        {
            "notification_id": "ntf-002",
            "created_at": d_minus_1,
            "event_type": "ORDER_STATUS_CHANGED",
            "subject": "Order Ready for Delivery — TB-2026-1041",
            "recipient": "rohan@example.com",
            "message": "Great news! Your Full-Canvas Three-Piece Suit (TB-2026-1041) has passed final inspection and is ready for courier delivery.",
            "topic_arn": SNS_TOPIC_ARN or "arn:aws:sns:ap-south-1:local-demo:TailorBookingNotifications",
            "sns_message_id": "local-sns-seed-0002",
            "delivery_mode": "local_simulated",
        },
        {
            "notification_id": "ntf-003",
            "created_at": now_iso(),
            "event_type": "DELIVERY_STATUS_CHANGED",
            "subject": "Garment Out for Delivery — TBD-2026-4812",
            "recipient": "ananya@example.com",
            "message": "Order TB-2026-1044 is now In Transit via White-Glove Atelier Courier (03:00 PM - 06:00 PM).",
            "topic_arn": SNS_TOPIC_ARN or "arn:aws:sns:ap-south-1:local-demo:TailorBookingNotifications",
            "sns_message_id": "local-sns-seed-0003",
            "delivery_mode": "local_simulated",
        },
    ]

    return {
        "users": users,
        "services": services,
        "appointments": appointments,
        "measurements": measurements,
        "orders": orders,
        "deliveries": deliveries,
        "notifications": notifications,
    }


# ---------------------------------------------------------------------------
# Data Access Layer: Local JSON Persistence & Amazon DynamoDB
# ---------------------------------------------------------------------------


class LocalJSONStore:
    """Thread-safe, atomic persistent JSON store inside instance/demo_data.json."""

    mode = "local"

    def __init__(self, file_path: Path):
        self.file_path = file_path
        self._lock = threading.RLock()
        self._ensure_initialized()

    def _ensure_initialized(self) -> None:
        with self._lock:
            if not self.file_path.exists():
                self.file_path.parent.mkdir(parents=True, exist_ok=True)
                self._write_raw(build_seed_data())
                logger.info("Initialized local demo store with seed data at %s", self.file_path)

    def _read_raw(self) -> Dict[str, List[Dict[str, Any]]]:
        with self._lock:
            try:
                with self.file_path.open("r", encoding="utf-8") as f:
                    data = json.load(f)
            except (json.JSONDecodeError, FileNotFoundError):
                data = build_seed_data()
                self._write_raw(data)
            for key in TABLE_CONFIG:
                data.setdefault(key, [])
            return data

    def _write_raw(self, data: Dict[str, List[Dict[str, Any]]]) -> None:
        with self._lock:
            fd, tmp_name = tempfile.mkstemp(dir=str(self.file_path.parent), suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
                    json.dump(data, tmp_file, indent=2)
                os.replace(tmp_name, self.file_path)
            except Exception:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
                raise

    def list_items(self, collection: str) -> List[Dict[str, Any]]:
        return copy.deepcopy(self._read_raw().get(collection, []))

    def get_by_pk(self, collection: str, pk_value: str) -> Optional[Dict[str, Any]]:
        pk = TABLE_CONFIG[collection]["pk"]
        assert pk is not None
        for item in self._read_raw().get(collection, []):
            if str(item.get(pk)) == str(pk_value):
                return copy.deepcopy(item)
        return None

    def get_by_key(self, collection: str, pk_value: str, sk_value: Optional[str] = None) -> Optional[Dict[str, Any]]:
        pk = TABLE_CONFIG[collection]["pk"]
        sk = TABLE_CONFIG[collection]["sk"]
        assert pk is not None
        for item in self._read_raw().get(collection, []):
            if str(item.get(pk)) == str(pk_value):
                if sk is None or sk_value is None or str(item.get(sk)) == str(sk_value):
                    return copy.deepcopy(item)
        return None

    def put_item(self, collection: str, item: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            data = self._read_raw()
            items = data.setdefault(collection, [])
            pk = TABLE_CONFIG[collection]["pk"]
            sk = TABLE_CONFIG[collection]["sk"]
            assert pk is not None
            replaced = False
            for idx, existing in enumerate(items):
                same_pk = str(existing.get(pk)) == str(item.get(pk))
                same_sk = (sk is None) or (str(existing.get(sk)) == str(item.get(sk)))
                if same_pk and same_sk:
                    items[idx] = copy.deepcopy(item)
                    replaced = True
                    break
            if not replaced:
                items.append(copy.deepcopy(item))
            self._write_raw(data)
            return copy.deepcopy(item)

    def replace_item(self, collection: str, old_item: Dict[str, Any], new_item: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self.delete_item(collection, old_item)
            return self.put_item(collection, new_item)

    def delete_item(self, collection: str, item: Dict[str, Any]) -> bool:
        with self._lock:
            data = self._read_raw()
            items = data.get(collection, [])
            pk = TABLE_CONFIG[collection]["pk"]
            sk = TABLE_CONFIG[collection]["sk"]
            assert pk is not None
            before = len(items)
            data[collection] = [
                x
                for x in items
                if not (
                    str(x.get(pk)) == str(item.get(pk))
                    and (sk is None or str(x.get(sk)) == str(item.get(sk)))
                )
            ]
            if len(data[collection]) < before:
                self._write_raw(data)
                return True
            return False

    def health(self) -> Dict[str, Any]:
        return {
            "backend": "Local JSON Store",
            "storage_path": "instance/demo_data.json",
            "status": "healthy",
        }


class DynamoDBStore:
    """Amazon DynamoDB store using Boto3 default credential provider chain (IAM Role / Instance Profile)."""

    mode = "aws"

    def __init__(self, region: str):
        if not BOTO3_AVAILABLE:
            raise RuntimeError("boto3 is not installed.")
        self.region = region
        cfg = BotoConfig(connect_timeout=3, read_timeout=5, retries={"max_attempts": 2})
        self.resource = boto3.resource("dynamodb", region_name=region, config=cfg)
        self.client = boto3.client("dynamodb", region_name=region, config=cfg)
        self.tables = {key: self.resource.Table(meta["name"]) for key, meta in TABLE_CONFIG.items()}

    def verify_connectivity(self) -> None:
        """Fail fast if credentials or DynamoDB tables are not reachable."""
        self.client.describe_table(TableName=TABLE_CONFIG["services"]["name"])

    def seed_if_empty(self) -> None:
        """Populate catalog & demo users in DynamoDB only if TailorServices is empty."""
        try:
            existing = self.list_items("services")
            if not existing:
                seed = build_seed_data()
                for col in ("users", "services"):
                    for row in seed[col]:
                        self.put_item(col, row)
                logger.info("Seeded TailorServices and TailorUsers into DynamoDB.")
        except (ClientError, BotoCoreError) as exc:
            logger.warning("Skipping optional DynamoDB auto-seed: %s", exc)

    def _key_dict(self, collection: str, item: Dict[str, Any]) -> Dict[str, Any]:
        meta = TABLE_CONFIG[collection]
        pk = meta["pk"]
        sk = meta["sk"]
        assert pk is not None
        key = {pk: item[pk]}
        if sk is not None:
            key[sk] = item[sk]
        return key

    def list_items(self, collection: str) -> List[Dict[str, Any]]:
        table = self.tables[collection]
        items: List[Dict[str, Any]] = []
        resp = table.scan()
        items.extend(resp.get("Items", []))
        while "LastEvaluatedKey" in resp:
            resp = table.scan(ExclusiveStartKey=resp["LastEvaluatedKey"])
            items.extend(resp.get("Items", []))
        return [from_dynamodb_safe(i) for i in items]

    def get_by_pk(self, collection: str, pk_value: str) -> Optional[Dict[str, Any]]:
        meta = TABLE_CONFIG[collection]
        pk = meta["pk"]
        sk = meta["sk"]
        assert pk is not None
        table = self.tables[collection]
        if sk is None:
            resp = table.get_item(Key={pk: pk_value})
            item = resp.get("Item")
            return from_dynamodb_safe(item) if item else None
        # For composite-key tables, query by partition key
        from boto3.dynamodb.conditions import Key

        resp = table.query(KeyConditionExpression=Key(pk).eq(pk_value), Limit=1)
        items = resp.get("Items", [])
        return from_dynamodb_safe(items[0]) if items else None

    def get_by_key(self, collection: str, pk_value: str, sk_value: Optional[str] = None) -> Optional[Dict[str, Any]]:
        meta = TABLE_CONFIG[collection]
        pk = meta["pk"]
        sk = meta["sk"]
        assert pk is not None
        if sk is None or sk_value is None:
            return self.get_by_pk(collection, pk_value)
        resp = self.tables[collection].get_item(Key={pk: pk_value, sk: sk_value})
        item = resp.get("Item")
        return from_dynamodb_safe(item) if item else None

    def put_item(self, collection: str, item: Dict[str, Any]) -> Dict[str, Any]:
        self.tables[collection].put_item(Item=to_dynamodb_safe(item))
        return copy.deepcopy(item)

    def replace_item(self, collection: str, old_item: Dict[str, Any], new_item: Dict[str, Any]) -> Dict[str, Any]:
        meta = TABLE_CONFIG[collection]
        sk = meta["sk"]
        if sk is not None and str(old_item.get(sk)) != str(new_item.get(sk)):
            self.delete_item(collection, old_item)
        return self.put_item(collection, new_item)

    def delete_item(self, collection: str, item: Dict[str, Any]) -> bool:
        self.tables[collection].delete_item(Key=self._key_dict(collection, item))
        return True

    def health(self) -> Dict[str, Any]:
        return {
            "backend": "Amazon DynamoDB",
            "region": self.region,
            "tables": {k: v["name"] for k, v in TABLE_CONFIG.items()},
            "status": "healthy",
        }


def init_store() -> Tuple[Any, str]:
    """Select AWS DynamoDB or Local JSON demo store based on APP_MODE and IAM availability."""
    if REQUESTED_MODE == "local":
        return LocalJSONStore(LOCAL_DATA_FILE), "APP_MODE=local explicitly configured."

    if BOTO3_AVAILABLE and REQUESTED_MODE in ("aws", "auto"):
        try:
            ddb = DynamoDBStore(AWS_REGION)
            ddb.verify_connectivity()
            ddb.seed_if_empty()
            logger.info("Connected to Amazon DynamoDB in region %s.", AWS_REGION)
            return ddb, "Connected to Amazon DynamoDB via IAM default credential chain."
        except (NoCredentialsError, ClientError, BotoCoreError, RuntimeError) as exc:
            if REQUESTED_MODE == "aws":
                logger.error("APP_MODE=aws requested, but DynamoDB connection failed: %s", exc)
                raise RuntimeError(f"Failed to connect to Amazon DynamoDB in AWS mode: {exc}") from exc
            reason = f"AWS DynamoDB unavailable ({type(exc).__name__}); running in Local Demo Mode."
            logger.info(reason)
            return LocalJSONStore(LOCAL_DATA_FILE), reason

    return LocalJSONStore(LOCAL_DATA_FILE), "Boto3 unavailable; running in Local Demo Mode."


# ---------------------------------------------------------------------------
# Amazon SNS Notification Service
# ---------------------------------------------------------------------------


class NotificationService:
    """Publishes project events via Amazon SNS (AWS mode) or logs locally (Demo mode)."""

    def __init__(self, store_ref: Any, mode: str, region: str, topic_arn: str):
        self.store = store_ref
        self.mode = mode
        self.region = region
        self.topic_arn = topic_arn
        self.sns_client = None
        if mode == "aws" and topic_arn and BOTO3_AVAILABLE:
            try:
                cfg = BotoConfig(connect_timeout=3, read_timeout=5, retries={"max_attempts": 2})
                self.sns_client = boto3.client("sns", region_name=region, config=cfg)
            except Exception as exc:
                logger.warning("Could not initialize SNS client: %s", exc)

    def publish(self, event_type: str, subject: str, message: str, recipient: str = "customer@tailorbooking.in") -> Dict[str, Any]:
        safe_subject = subject[:95]
        effective_topic = self.topic_arn or f"arn:aws:sns:{self.region}:local-demo:TailorBookingNotifications"
        delivery_mode = "local_simulated"
        message_id = f"local-sns-{uuid.uuid4().hex[:12]}"
        error_note = None

        if self.sns_client and self.topic_arn:
            try:
                resp = self.sns_client.publish(
                    TopicArn=self.topic_arn,
                    Subject=safe_subject,
                    Message=f"{message}\n\nEvent: {event_type}\nRecipient: {recipient}\nSent by TailorBooking",
                    MessageAttributes={
                        "event_type": {"DataType": "String", "StringValue": event_type},
                        "recipient": {"DataType": "String", "StringValue": recipient},
                    },
                )
                message_id = resp.get("MessageId", message_id)
                delivery_mode = "aws_sns_published"
                logger.info("SNS published [%s] MessageId=%s", event_type, message_id)
            except (ClientError, BotoCoreError, NoCredentialsError) as exc:
                error_note = str(exc)
                delivery_mode = "sns_error_fallback"
                logger.warning("SNS publish failed (%s); recorded locally instead.", exc)
        else:
            logger.info("[LOCAL SNS SIMULATED] Event=%s | To=%s | Subject=%s | %s", event_type, recipient, safe_subject, message)

        record: Dict[str, Any] = {
            "notification_id": f"ntf-{uuid.uuid4().hex[:8]}",
            "created_at": now_iso(),
            "event_type": event_type,
            "subject": safe_subject,
            "recipient": recipient,
            "message": message,
            "topic_arn": effective_topic,
            "sns_message_id": message_id,
            "delivery_mode": delivery_mode,
        }
        if error_note:
            record["error"] = error_note
        try:
            self.store.put_item("notifications", record)
        except Exception as exc:
            logger.warning("Failed to persist notification audit log: %s", exc)
        return record


# ---------------------------------------------------------------------------
# Flask App Initialization
# ---------------------------------------------------------------------------

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

store, MODE_REASON = init_store()
notifier = NotificationService(store, store.mode, AWS_REGION, SNS_TOPIC_ARN)


def current_user() -> Optional[Dict[str, Any]]:
    uid = session.get("user_id")
    if not uid:
        return None
    user = store.get_by_pk("users", uid)
    return sanitize_user(user) if user else None


@app.context_processor
def inject_globals() -> Dict[str, Any]:
    return {
        "app_mode": store.mode,
        "aws_region": AWS_REGION,
        "current_user": current_user(),
        "order_stages": ORDER_STAGES,
    }


def login_required(fn: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if not session.get("user_id"):
            return jsonify({"error": "Please sign in to continue.", "code": "AUTH_REQUIRED"}), 401
        return fn(*args, **kwargs)

    return wrapper


def admin_required(fn: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        user = current_user()
        if not user:
            return jsonify({"error": "Please sign in to continue.", "code": "AUTH_REQUIRED"}), 401
        if user.get("role") != "admin":
            return jsonify({"error": "Atelier staff privileges required for this action."}), 403
        return fn(*args, **kwargs)

    return wrapper


def api_error_handler(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Convert AWS or validation errors into clean JSON API responses."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except (ClientError, BotoCoreError) as exc:
            logger.exception("AWS service error in %s", fn.__name__)
            return jsonify({"error": "AWS service request failed. Check IAM permissions and resource configuration.", "detail": str(exc)}), 502
        except Exception:
            logger.exception("Unexpected error in %s", fn.__name__)
            return jsonify({"error": "An unexpected server error occurred."}), 500

    return wrapper


# ---------------------------------------------------------------------------
# Error Handlers
# ---------------------------------------------------------------------------


@app.errorhandler(404)
def handle_404(err: Any) -> Any:
    if request.path.startswith("/api/"):
        return jsonify({"error": "Resource not found."}), 404
    return render_template("index.html", error_banner="The page you requested was not found."), 404


@app.errorhandler(500)
def handle_500(err: Any) -> Any:
    if request.path.startswith("/api/"):
        return jsonify({"error": "Internal server error."}), 500
    return render_template("index.html", error_banner="Something went wrong on our side."), 500


# ---------------------------------------------------------------------------
# HTML Page Routes
# ---------------------------------------------------------------------------


@app.route("/")
def page_index() -> str:
    services = sorted(store.list_items("services"), key=lambda s: (not s.get("popular", False), s.get("base_price", 0)))
    return render_template("index.html", services=services[:6], tailors=TAILORS)


@app.route("/services")
def page_services() -> str:
    return render_template("services.html", tailors=TAILORS)


@app.route("/appointments")
def page_appointments() -> str:
    return render_template("appointments.html", tailors=TAILORS, time_slots=TIME_SLOTS)


@app.route("/orders")
def page_orders() -> str:
    return render_template("orders.html", tailors=TAILORS, order_stages=ORDER_STAGES)


@app.route("/deliveries")
def page_deliveries() -> str:
    return render_template("deliveries.html", delivery_types=DELIVERY_TYPES, delivery_windows=DELIVERY_WINDOWS)


@app.route("/atelier")
def page_atelier() -> Any:
    return render_template(
        "atelier.html",
        tailors=TAILORS,
        order_stages=ORDER_STAGES,
        appointment_statuses=APPOINTMENT_STATUSES,
        delivery_statuses=DELIVERY_STATUSES,
    )


@app.route("/login")
def page_login() -> Any:
    if session.get("user_id"):
        user = current_user()
        if user and user.get("role") == "admin":
            return redirect(url_for("page_atelier"))
        return redirect(url_for("page_appointments"))
    return render_template("login.html")


# ---------------------------------------------------------------------------
# API: Health & Metadata
# ---------------------------------------------------------------------------


@app.route("/api/health", methods=["GET"])
def api_health() -> Any:
    return jsonify(
        {
            "app": "TailorBooking",
            "mode": store.mode,
            "mode_reason": MODE_REASON,
            "aws_region": AWS_REGION,
            "sns_configured": bool(store.mode == "aws" and SNS_TOPIC_ARN and notifier.sns_client),
            "sns_topic_arn": SNS_TOPIC_ARN if SNS_TOPIC_ARN else None,
            "storage": store.health(),
            "timestamp": now_iso(),
        }
    )


@app.route("/api/tailors", methods=["GET"])
def api_tailors() -> Any:
    return jsonify({"tailors": TAILORS, "time_slots": TIME_SLOTS, "delivery_windows": DELIVERY_WINDOWS, "delivery_types": DELIVERY_TYPES})


# ---------------------------------------------------------------------------
# API: Authentication
# ---------------------------------------------------------------------------


@app.route("/api/auth/me", methods=["GET"])
def api_auth_me() -> Any:
    user = current_user()
    if not user:
        return jsonify({"authenticated": False, "user": None})
    return jsonify({"authenticated": True, "user": user})


@app.route("/api/auth/register", methods=["POST"])
@api_error_handler
def api_auth_register() -> Any:
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    phone = (data.get("phone") or "").strip()
    address = (data.get("address") or "").strip()
    password = data.get("password") or ""

    if len(name) < 2:
        raise ValueError("Full name must be at least 2 characters.")
    if not is_valid_email(email):
        raise ValueError("Please enter a valid email address.")
    if len(password) < 6:
        raise ValueError("Password must be at least 6 characters.")

    for existing in store.list_items("users"):
        if (existing.get("email") or "").lower() == email:
            return jsonify({"error": "An account with this email already exists."}), 409

    user = {
        "user_id": f"usr-{uuid.uuid4().hex[:8]}",
        "name": name,
        "email": email,
        "phone": phone,
        "address": address,
        "role": "customer",
        "password_hash": generate_password_hash(password),
        "created_at": now_iso(),
    }
    store.put_item("users", user)
    session["user_id"] = user["user_id"]
    session["role"] = user["role"]

    notifier.publish(
        event_type="CUSTOMER_REGISTERED",
        subject="Welcome to TailorBooking Atelier",
        message=f"Welcome {name}! Your TailorBooking account is ready for appointments, bespoke orders, and delivery scheduling.",
        recipient=email,
    )
    return jsonify({"message": "Account created successfully.", "user": sanitize_user(user)}), 201


@app.route("/api/auth/login", methods=["POST"])
@api_error_handler
def api_auth_login() -> Any:
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not email or not password:
        raise ValueError("Email and password are required.")

    matched = None
    for user in store.list_items("users"):
        if (user.get("email") or "").lower() == email:
            matched = user
            break

    if not matched or not check_password_hash(matched.get("password_hash", ""), password):
        return jsonify({"error": "Invalid email or password."}), 401

    session["user_id"] = matched["user_id"]
    session["role"] = matched.get("role", "customer")
    return jsonify({"message": f"Welcome back, {matched['name']}.", "user": sanitize_user(matched)})


@app.route("/api/auth/logout", methods=["POST"])
def api_auth_logout() -> Any:
    session.clear()
    return jsonify({"message": "Signed out successfully."})


# ---------------------------------------------------------------------------
# API: Tailoring Services Catalog (CRUD)
# ---------------------------------------------------------------------------


@app.route("/api/services", methods=["GET"])
@api_error_handler
def api_services_list() -> Any:
    category = (request.args.get("category") or "").strip()
    search = (request.args.get("q") or "").strip().lower()
    sort_by = (request.args.get("sort") or "popular").strip()

    items = store.list_items("services")
    if category and category.lower() != "all":
        items = [s for s in items if (s.get("category") or "").lower() == category.lower()]
    if search:
        items = [
            s
            for s in items
            if search in (s.get("name") or "").lower()
            or search in (s.get("description") or "").lower()
            or search in (s.get("category") or "").lower()
        ]

    if sort_by == "price_asc":
        items.sort(key=lambda s: float(s.get("base_price", 0)))
    elif sort_by == "price_desc":
        items.sort(key=lambda s: float(s.get("base_price", 0)), reverse=True)
    elif sort_by == "duration":
        items.sort(key=lambda s: int(s.get("duration_days", 99)))
    else:
        items.sort(key=lambda s: (not s.get("popular", False), float(s.get("base_price", 0))))

    categories = sorted({s.get("category", "General") for s in store.list_items("services")})
    return jsonify({"services": items, "categories": categories})


@app.route("/api/services/<service_id>", methods=["GET"])
@api_error_handler
def api_service_get(service_id: str) -> Any:
    item = store.get_by_pk("services", service_id)
    if not item:
        return jsonify({"error": "Service not found."}), 404
    return jsonify({"service": item})


@app.route("/api/services", methods=["POST"])
@admin_required
@api_error_handler
def api_service_create() -> Any:
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    category = (data.get("category") or "Bespoke Suits").strip()
    description = (data.get("description") or "").strip()
    base_price = safe_float(data.get("base_price"), "Base price", 100, 500000)
    duration_days = int(data.get("duration_days") or 7)
    fittings_included = int(data.get("fittings_included") or 1)
    fabrics_raw = data.get("fabric_options") or []
    if isinstance(fabrics_raw, str):
        fabrics = [f.strip() for f in fabrics_raw.split(",") if f.strip()]
    else:
        fabrics = [str(f).strip() for f in fabrics_raw if str(f).strip()]
    image = (data.get("image") or "/static/images/service_suit.jpg").strip()

    if len(name) < 3:
        raise ValueError("Service name must be at least 3 characters.")
    if base_price is None:
        raise ValueError("Base price is required.")
    if duration_days < 1 or duration_days > 120:
        raise ValueError("Turnaround days must be between 1 and 120.")

    service = {
        "service_id": f"srv-{uuid.uuid4().hex[:6]}",
        "name": name,
        "category": category,
        "description": description or "Custom tailored garment crafted by our master atelier.",
        "base_price": base_price,
        "duration_days": duration_days,
        "fittings_included": max(0, min(fittings_included, 5)),
        "fabric_options": fabrics or ["House Signature Wool", "Organic Linen"],
        "image": image if image.startswith("/static/") else "/static/images/service_suit.jpg",
        "popular": bool(data.get("popular", False)),
    }
    store.put_item("services", service)
    return jsonify({"message": "Service added to catalog.", "service": service}), 201


@app.route("/api/services/<service_id>", methods=["PUT"])
@admin_required
@api_error_handler
def api_service_update(service_id: str) -> Any:
    existing = store.get_by_pk("services", service_id)
    if not existing:
        return jsonify({"error": "Service not found."}), 404
    data = request.get_json(silent=True) or {}
    updated = copy.deepcopy(existing)

    if "name" in data:
        name = str(data["name"]).strip()
        if len(name) < 3:
            raise ValueError("Service name must be at least 3 characters.")
        updated["name"] = name
    if "category" in data:
        updated["category"] = str(data["category"]).strip() or updated["category"]
    if "description" in data:
        updated["description"] = str(data["description"]).strip()
    if "base_price" in data:
        price = safe_float(data["base_price"], "Base price", 100, 500000)
        if price is not None:
            updated["base_price"] = price
    if "duration_days" in data:
        days = int(data["duration_days"])
        if days < 1 or days > 120:
            raise ValueError("Turnaround days must be between 1 and 120.")
        updated["duration_days"] = days
    if "fittings_included" in data:
        updated["fittings_included"] = max(0, min(int(data["fittings_included"]), 5))
    if "popular" in data:
        updated["popular"] = bool(data["popular"])
    if "fabric_options" in data:
        fr = data["fabric_options"]
        updated["fabric_options"] = [f.strip() for f in (fr.split(",") if isinstance(fr, str) else fr) if str(f).strip()]
    if "image" in data and str(data["image"]).startswith("/static/"):
        updated["image"] = str(data["image"]).strip()

    store.put_item("services", updated)
    return jsonify({"message": "Service updated.", "service": updated})


@app.route("/api/services/<service_id>", methods=["DELETE"])
@admin_required
@api_error_handler
def api_service_delete(service_id: str) -> Any:
    existing = store.get_by_pk("services", service_id)
    if not existing:
        return jsonify({"error": "Service not found."}), 404
    store.delete_item("services", existing)
    return jsonify({"message": "Service removed from catalog."})


# ---------------------------------------------------------------------------
# API: Appointments (CRUD + Slot Conflict Check + SNS)
# ---------------------------------------------------------------------------


def _has_slot_conflict(tailor_id: str, scheduled_date: str, time_slot: str, exclude_id: Optional[str] = None) -> bool:
    for apt in store.list_items("appointments"):
        if exclude_id and apt.get("appointment_id") == exclude_id:
            continue
        if apt.get("status") == "Cancelled":
            continue
        if (
            apt.get("tailor_id") == tailor_id
            and apt.get("scheduled_date") == scheduled_date
            and apt.get("time_slot") == time_slot
        ):
            return True
    return False


@app.route("/api/appointments/availability", methods=["GET"])
@api_error_handler
def api_appointment_availability() -> Any:
    tailor_id = (request.args.get("tailor_id") or "").strip()
    date_str = (request.args.get("date") or "").strip()
    if not tailor_id or not is_valid_date(date_str):
        return jsonify({"booked_slots": [], "available_slots": TIME_SLOTS})
    booked = [
        apt["time_slot"]
        for apt in store.list_items("appointments")
        if apt.get("tailor_id") == tailor_id and apt.get("scheduled_date") == date_str and apt.get("status") != "Cancelled"
    ]
    return jsonify({"booked_slots": booked, "available_slots": [s for s in TIME_SLOTS if s not in booked]})


@app.route("/api/appointments", methods=["GET"])
@login_required
@api_error_handler
def api_appointments_list() -> Any:
    user = current_user()
    assert user is not None
    items = store.list_items("appointments")
    if user.get("role") != "admin":
        items = [a for a in items if a.get("customer_id") == user["user_id"]]
    status_filter = (request.args.get("status") or "").strip()
    if status_filter and status_filter.lower() != "all":
        items = [a for a in items if (a.get("status") or "").lower() == status_filter.lower()]
    items.sort(key=lambda a: (a.get("scheduled_date", ""), a.get("time_slot", "")))
    return jsonify({"appointments": items})


@app.route("/api/appointments", methods=["POST"])
@login_required
@api_error_handler
def api_appointments_create() -> Any:
    user = current_user()
    assert user is not None
    data = request.get_json(silent=True) or {}

    service_id = (data.get("service_id") or "").strip()
    tailor_id = (data.get("tailor_id") or "").strip()
    scheduled_date = (data.get("scheduled_date") or "").strip()
    time_slot = (data.get("time_slot") or "").strip()
    visit_type = (data.get("visit_type") or "In-Atelier").strip()
    address = (data.get("address") or "").strip()
    notes = (data.get("notes") or "").strip()

    service = store.get_by_pk("services", service_id)
    if not service:
        raise ValueError("Please select a valid tailoring service.")
    tailor = tailor_lookup(tailor_id)
    if not tailor:
        raise ValueError("Please select a valid master tailor.")
    if not is_valid_date(scheduled_date):
        raise ValueError("Please select a valid appointment date.")
    if dt.date.fromisoformat(scheduled_date) < dt.date.today():
        raise ValueError("Appointment date cannot be in the past.")
    if time_slot not in TIME_SLOTS:
        raise ValueError("Please select a valid time slot.")
    if visit_type not in ("In-Atelier", "Doorstep Home Visit"):
        raise ValueError("Visit type must be In-Atelier or Doorstep Home Visit.")
    if visit_type == "Doorstep Home Visit" and len(address) < 8:
        raise ValueError("Please provide your full address for a doorstep home visit.")

    if _has_slot_conflict(tailor_id, scheduled_date, time_slot):
        return jsonify({"error": f"{tailor['name']} is already booked on {scheduled_date} at {time_slot}. Please pick another slot."}), 409

    apt = {
        "appointment_id": f"apt-{secrets.randbelow(8999) + 1000}",
        "scheduled_date": scheduled_date,
        "time_slot": time_slot,
        "customer_id": user["user_id"],
        "customer_name": user["name"],
        "customer_email": user["email"],
        "customer_phone": data.get("phone") or user.get("phone", ""),
        "service_id": service["service_id"],
        "service_name": service["name"],
        "tailor_id": tailor["tailor_id"],
        "tailor_name": tailor["name"],
        "visit_type": visit_type,
        "address": address if visit_type == "Doorstep Home Visit" else "14 Lavelle Road, Heritage Atelier, Bengaluru",
        "status": "Pending",
        "notes": notes,
        "created_at": now_iso(),
    }
    store.put_item("appointments", apt)

    notif = notifier.publish(
        event_type="APPOINTMENT_BOOKED",
        subject=f"TailorBooking Appointment Requested — {apt['appointment_id']}",
        message=f"{user['name']} booked a {visit_type} fitting for {service['name']} with {tailor['name']} on {scheduled_date} at {time_slot}.",
        recipient=user["email"],
    )
    return jsonify({"message": "Appointment booked successfully.", "appointment": apt, "notification": notif}), 201


@app.route("/api/appointments/<appointment_id>", methods=["PUT"])
@login_required
@api_error_handler
def api_appointments_update(appointment_id: str) -> Any:
    user = current_user()
    assert user is not None
    existing = store.get_by_pk("appointments", appointment_id)
    if not existing:
        return jsonify({"error": "Appointment not found."}), 404
    if user.get("role") != "admin" and existing.get("customer_id") != user["user_id"]:
        return jsonify({"error": "Not authorized to modify this appointment."}), 403

    data = request.get_json(silent=True) or {}
    updated = copy.deepcopy(existing)

    new_date = (data.get("scheduled_date") or existing["scheduled_date"]).strip()
    new_slot = (data.get("time_slot") or existing["time_slot"]).strip()
    new_tailor_id = (data.get("tailor_id") or existing["tailor_id"]).strip()

    if not is_valid_date(new_date):
        raise ValueError("Invalid appointment date.")
    if new_slot not in TIME_SLOTS:
        raise ValueError("Invalid time slot.")
    tailor = tailor_lookup(new_tailor_id)
    if not tailor:
        raise ValueError("Invalid tailor selection.")

    if "status" in data:
        new_status = str(data["status"]).strip()
        if new_status not in APPOINTMENT_STATUSES:
            raise ValueError("Invalid appointment status.")
        if user.get("role") != "admin" and new_status not in ("Cancelled", existing["status"]):
            return jsonify({"error": "Only atelier staff can confirm or complete appointments."}), 403
        updated["status"] = new_status

    if updated["status"] != "Cancelled" and (
        new_date != existing["scheduled_date"]
        or new_slot != existing["time_slot"]
        or new_tailor_id != existing["tailor_id"]
    ):
        if _has_slot_conflict(new_tailor_id, new_date, new_slot, exclude_id=appointment_id):
            return jsonify({"error": f"{tailor['name']} is already booked on {new_date} at {new_slot}."}), 409

    updated["scheduled_date"] = new_date
    updated["time_slot"] = new_slot
    updated["tailor_id"] = tailor["tailor_id"]
    updated["tailor_name"] = tailor["name"]
    if "visit_type" in data and data["visit_type"] in ("In-Atelier", "Doorstep Home Visit"):
        updated["visit_type"] = data["visit_type"]
    if "address" in data:
        updated["address"] = str(data["address"]).strip()
    if "notes" in data:
        updated["notes"] = str(data["notes"]).strip()

    # replace_item cleanly handles composite sort key (scheduled_date) changes in DynamoDB
    store.replace_item("appointments", existing, updated)

    notif = notifier.publish(
        event_type="APPOINTMENT_UPDATED",
        subject=f"Appointment {updated['status']} — {appointment_id}",
        message=f"Appointment {appointment_id} for {updated['service_name']} is now {updated['status']} ({updated['scheduled_date']} at {updated['time_slot']} with {updated['tailor_name']}).",
        recipient=updated.get("customer_email", user["email"]),
    )
    return jsonify({"message": "Appointment updated.", "appointment": updated, "notification": notif})


@app.route("/api/appointments/<appointment_id>", methods=["DELETE"])
@login_required
@api_error_handler
def api_appointments_delete(appointment_id: str) -> Any:
    user = current_user()
    assert user is not None
    existing = store.get_by_pk("appointments", appointment_id)
    if not existing:
        return jsonify({"error": "Appointment not found."}), 404
    if user.get("role") != "admin" and existing.get("customer_id") != user["user_id"]:
        return jsonify({"error": "Not authorized to delete this appointment."}), 403
    store.delete_item("appointments", existing)
    return jsonify({"message": "Appointment removed."})


# ---------------------------------------------------------------------------
# API: Measurement Profiles (CRUD)
# ---------------------------------------------------------------------------


@app.route("/api/measurements", methods=["GET"])
@login_required
@api_error_handler
def api_measurements_list() -> Any:
    user = current_user()
    assert user is not None
    items = store.list_items("measurements")
    if user.get("role") != "admin":
        items = [m for m in items if m.get("customer_id") == user["user_id"]]
    items.sort(key=lambda m: m.get("updated_at", ""), reverse=True)
    return jsonify({"measurements": items})


@app.route("/api/measurements", methods=["POST"])
@login_required
@api_error_handler
def api_measurements_create() -> Any:
    user = current_user()
    assert user is not None
    data = request.get_json(silent=True) or {}
    label = (data.get("label") or "").strip()
    if len(label) < 2:
        raise ValueError("Profile label is required (e.g., 'Formal Suit Block').")
    unit = data.get("unit") if data.get("unit") in ("inches", "cm") else "inches"
    target_customer_id = data.get("customer_id") if user.get("role") == "admin" and data.get("customer_id") else user["user_id"]

    profile = {
        "customer_id": target_customer_id,
        "profile_id": f"msr-{uuid.uuid4().hex[:6]}",
        "label": label,
        "unit": unit,
        "chest": safe_float(data.get("chest"), "Chest", 10, 200),
        "waist": safe_float(data.get("waist"), "Waist", 10, 200),
        "hip": safe_float(data.get("hip"), "Hip", 10, 220),
        "shoulder": safe_float(data.get("shoulder"), "Shoulder", 8, 100),
        "sleeve": safe_float(data.get("sleeve"), "Sleeve", 10, 120),
        "neck": safe_float(data.get("neck"), "Neck", 8, 80),
        "inseam": safe_float(data.get("inseam"), "Inseam", 10, 130),
        "outseam": safe_float(data.get("outseam"), "Outseam", 15, 160),
        "jacket_length": safe_float(data.get("jacket_length"), "Jacket length", 10, 150),
        "posture_notes": (data.get("posture_notes") or "").strip(),
        "updated_at": now_iso(),
    }
    store.put_item("measurements", profile)
    return jsonify({"message": "Measurement profile saved.", "measurement": profile}), 201


@app.route("/api/measurements/<profile_id>", methods=["PUT"])
@login_required
@api_error_handler
def api_measurements_update(profile_id: str) -> Any:
    user = current_user()
    assert user is not None
    existing = next((m for m in store.list_items("measurements") if m.get("profile_id") == profile_id), None)
    if not existing:
        return jsonify({"error": "Measurement profile not found."}), 404
    if user.get("role") != "admin" and existing.get("customer_id") != user["user_id"]:
        return jsonify({"error": "Not authorized to edit this profile."}), 403

    data = request.get_json(silent=True) or {}
    updated = copy.deepcopy(existing)
    if "label" in data and str(data["label"]).strip():
        updated["label"] = str(data["label"]).strip()
    if "unit" in data and data["unit"] in ("inches", "cm"):
        updated["unit"] = data["unit"]
    for field in ("chest", "waist", "hip", "shoulder", "sleeve", "neck", "inseam", "outseam", "jacket_length"):
        if field in data:
            updated[field] = safe_float(data[field], field.replace("_", " ").title(), 8, 220)
    if "posture_notes" in data:
        updated["posture_notes"] = str(data["posture_notes"]).strip()
    updated["updated_at"] = now_iso()

    store.put_item("measurements", updated)
    return jsonify({"message": "Measurement profile updated.", "measurement": updated})


@app.route("/api/measurements/<profile_id>", methods=["DELETE"])
@login_required
@api_error_handler
def api_measurements_delete(profile_id: str) -> Any:
    user = current_user()
    assert user is not None
    existing = next((m for m in store.list_items("measurements") if m.get("profile_id") == profile_id), None)
    if not existing:
        return jsonify({"error": "Measurement profile not found."}), 404
    if user.get("role") != "admin" and existing.get("customer_id") != user["user_id"]:
        return jsonify({"error": "Not authorized to delete this profile."}), 403
    store.delete_item("measurements", existing)
    return jsonify({"message": "Measurement profile deleted."})


# ---------------------------------------------------------------------------
# API: Tailoring Orders (CRUD + Public Tracking + SNS)
# ---------------------------------------------------------------------------


@app.route("/api/orders/track/<order_code>", methods=["GET"])
@api_error_handler
def api_order_track(order_code: str) -> Any:
    code = order_code.strip().upper()
    matched = next((o for o in store.list_items("orders") if (o.get("order_code") or "").upper() == code), None)
    if not matched:
        return jsonify({"error": f"No order found matching code '{code}'."}), 404

    linked_delivery = next((d for d in store.list_items("deliveries") if d.get("order_id") == matched["order_id"]), None)
    public_order = {
        "order_code": matched["order_code"],
        "service_name": matched["service_name"],
        "tailor_name": matched["tailor_name"],
        "fabric": matched["fabric"],
        "status": matched["status"],
        "estimated_ready_date": matched["estimated_ready_date"],
        "stage_history": matched.get("stage_history", []),
        "created_at": matched["created_at"],
        "delivery": {
            "tracking_code": linked_delivery["tracking_code"],
            "status": linked_delivery["status"],
            "delivery_date": linked_delivery["delivery_date"],
            "time_window": linked_delivery["time_window"],
            "delivery_type": linked_delivery["delivery_type"],
        }
        if linked_delivery
        else None,
    }
    return jsonify({"order": public_order, "stages": ORDER_STAGES})


@app.route("/api/orders", methods=["GET"])
@login_required
@api_error_handler
def api_orders_list() -> Any:
    user = current_user()
    assert user is not None
    items = store.list_items("orders")
    if user.get("role") != "admin":
        items = [o for o in items if o.get("customer_id") == user["user_id"]]
    status_filter = (request.args.get("status") or "").strip()
    if status_filter and status_filter.lower() != "all":
        items = [o for o in items if (o.get("status") or "").lower() == status_filter.lower()]
    items.sort(key=lambda o: o.get("created_at", ""), reverse=True)
    return jsonify({"orders": items, "stages": ORDER_STAGES})


@app.route("/api/orders", methods=["POST"])
@login_required
@api_error_handler
def api_orders_create() -> Any:
    user = current_user()
    assert user is not None
    data = request.get_json(silent=True) or {}

    service_id = (data.get("service_id") or "").strip()
    service = store.get_by_pk("services", service_id)
    if not service:
        raise ValueError("Please select a valid tailoring service.")

    tailor_id = (data.get("tailor_id") or TAILORS[0]["tailor_id"]).strip()
    tailor = tailor_lookup(tailor_id) or TAILORS[0]

    fabric = (data.get("fabric") or (service.get("fabric_options") or ["House Fabric"])[0]).strip()
    style_prefs = (data.get("style_prefs") or "").strip()
    measurement_profile_id = (data.get("measurement_profile_id") or "").strip()
    measurement_label = "To be measured at fitting"
    if measurement_profile_id:
        msr = next((m for m in store.list_items("measurements") if m.get("profile_id") == measurement_profile_id), None)
        if msr:
            measurement_label = msr["label"]
        else:
            measurement_profile_id = ""

    duration_days = int(service.get("duration_days", 10))
    ready_date = today_str(duration_days)
    ts = now_iso()

    order = {
        "order_id": f"ord-{uuid.uuid4().hex[:6]}",
        "created_at": ts,
        "order_code": generate_order_code(),
        "customer_id": user["user_id"],
        "customer_name": user["name"],
        "customer_email": user["email"],
        "service_id": service["service_id"],
        "service_name": service["name"],
        "tailor_id": tailor["tailor_id"],
        "tailor_name": tailor["name"],
        "fabric": fabric,
        "measurement_profile_id": measurement_profile_id,
        "measurement_label": measurement_label,
        "style_prefs": style_prefs,
        "price": float(service["base_price"]),
        "status": "Order Placed",
        "estimated_ready_date": ready_date,
        "stage_history": [
            {"stage": "Order Placed", "timestamp": ts, "note": f"Order created with {fabric}."},
        ],
    }
    store.put_item("orders", order)

    notif = notifier.publish(
        event_type="ORDER_CREATED",
        subject=f"TailorBooking Order Confirmed — {order['order_code']}",
        message=f"Thank you {user['name']}! Your order {order['order_code']} ({service['name']}, {fabric}) is confirmed at ₹{int(order['price']):,}. Estimated ready date: {ready_date}.",
        recipient=user["email"],
    )
    return jsonify({"message": f"Order {order['order_code']} placed successfully.", "order": order, "notification": notif}), 201


@app.route("/api/orders/<order_id>", methods=["PUT"])
@login_required
@api_error_handler
def api_orders_update(order_id: str) -> Any:
    user = current_user()
    assert user is not None
    existing = store.get_by_pk("orders", order_id)
    if not existing:
        return jsonify({"error": "Order not found."}), 404
    if user.get("role") != "admin" and existing.get("customer_id") != user["user_id"]:
        return jsonify({"error": "Not authorized to update this order."}), 403

    data = request.get_json(silent=True) or {}
    updated = copy.deepcopy(existing)
    status_changed = False

    if "status" in data:
        new_status = str(data["status"]).strip()
        if new_status not in ORDER_STATUS_ALL:
            raise ValueError("Invalid order status.")
        if user.get("role") != "admin" and new_status != "Cancelled":
            return jsonify({"error": "Only atelier staff can advance garment production stages."}), 403
        if user.get("role") != "admin" and new_status == "Cancelled" and existing.get("status") not in ("Order Placed",):
            return jsonify({"error": "Orders already in cutting/stitching can only be cancelled by contacting the atelier."}), 400
        if new_status != existing.get("status"):
            updated["status"] = new_status
            stage_note = (data.get("stage_note") or f"Status updated to {new_status}.").strip()
            history = list(updated.get("stage_history", []))
            history.append({"stage": new_status, "timestamp": now_iso(), "note": stage_note})
            updated["stage_history"] = history
            status_changed = True

    if "fabric" in data and str(data["fabric"]).strip():
        updated["fabric"] = str(data["fabric"]).strip()
    if "style_prefs" in data:
        updated["style_prefs"] = str(data["style_prefs"]).strip()
    if "estimated_ready_date" in data and is_valid_date(str(data["estimated_ready_date"])):
        updated["estimated_ready_date"] = str(data["estimated_ready_date"])
    if "tailor_id" in data and user.get("role") == "admin":
        t = tailor_lookup(str(data["tailor_id"]))
        if t:
            updated["tailor_id"] = t["tailor_id"]
            updated["tailor_name"] = t["name"]
    if "measurement_profile_id" in data:
        mid = str(data["measurement_profile_id"]).strip()
        if mid:
            msr = next((m for m in store.list_items("measurements") if m.get("profile_id") == mid), None)
            if msr:
                updated["measurement_profile_id"] = mid
                updated["measurement_label"] = msr["label"]
        else:
            updated["measurement_profile_id"] = ""
            updated["measurement_label"] = "To be measured at fitting"

    store.put_item("orders", updated)

    notif = None
    if status_changed:
        notif = notifier.publish(
            event_type="ORDER_STATUS_CHANGED",
            subject=f"Order Update {updated['order_code']}: {updated['status']}",
            message=f"Your order {updated['order_code']} ({updated['service_name']}) has moved to '{updated['status']}'.",
            recipient=updated.get("customer_email", user["email"]),
        )
    return jsonify({"message": "Order updated.", "order": updated, "notification": notif})


@app.route("/api/orders/<order_id>", methods=["DELETE"])
@login_required
@api_error_handler
def api_orders_delete(order_id: str) -> Any:
    user = current_user()
    assert user is not None
    existing = store.get_by_pk("orders", order_id)
    if not existing:
        return jsonify({"error": "Order not found."}), 404
    if user.get("role") != "admin":
        if existing.get("customer_id") != user["user_id"]:
            return jsonify({"error": "Not authorized to delete this order."}), 403
        if existing.get("status") not in ("Order Placed", "Cancelled"):
            return jsonify({"error": "Only draft/cancelled orders can be deleted by customers."}), 400
    store.delete_item("orders", existing)
    return jsonify({"message": "Order removed."})


# ---------------------------------------------------------------------------
# API: Delivery & Pickup Scheduling (CRUD + SNS)
# ---------------------------------------------------------------------------


@app.route("/api/deliveries", methods=["GET"])
@login_required
@api_error_handler
def api_deliveries_list() -> Any:
    user = current_user()
    assert user is not None
    items = store.list_items("deliveries")
    if user.get("role") != "admin":
        items = [d for d in items if d.get("customer_id") == user["user_id"]]
    status_filter = (request.args.get("status") or "").strip()
    if status_filter and status_filter.lower() != "all":
        items = [d for d in items if (d.get("status") or "").lower() == status_filter.lower()]
    items.sort(key=lambda d: (d.get("delivery_date", ""), d.get("created_at", "")))
    return jsonify({"deliveries": items})


@app.route("/api/deliveries", methods=["POST"])
@login_required
@api_error_handler
def api_deliveries_create() -> Any:
    user = current_user()
    assert user is not None
    data = request.get_json(silent=True) or {}

    order_id = (data.get("order_id") or "").strip()
    order = store.get_by_pk("orders", order_id)
    if not order:
        raise ValueError("Please select a valid order for delivery scheduling.")
    if user.get("role") != "admin" and order.get("customer_id") != user["user_id"]:
        return jsonify({"error": "You can only schedule delivery for your own orders."}), 403

    delivery_date = (data.get("delivery_date") or "").strip()
    delivery_type = (data.get("delivery_type") or DELIVERY_TYPES[0]).strip()
    time_window = (data.get("time_window") or DELIVERY_WINDOWS[0]).strip()
    address = (data.get("address") or user.get("address") or "").strip()
    instructions = (data.get("instructions") or "").strip()

    if not is_valid_date(delivery_date):
        raise ValueError("Please select a valid delivery date.")
    if dt.date.fromisoformat(delivery_date) < dt.date.today():
        raise ValueError("Delivery date cannot be in the past.")
    if delivery_type not in DELIVERY_TYPES:
        raise ValueError("Invalid delivery option selected.")
    if time_window not in DELIVERY_WINDOWS:
        raise ValueError("Invalid delivery time window.")
    if delivery_type != "In-Atelier Pickup" and len(address) < 8:
        raise ValueError("Please provide a complete delivery address.")

    delivery = {
        "delivery_id": f"del-{secrets.randbelow(8999) + 1000}",
        "delivery_date": delivery_date,
        "order_id": order["order_id"],
        "order_code": order["order_code"],
        "customer_id": order["customer_id"],
        "customer_name": order["customer_name"],
        "delivery_type": delivery_type,
        "time_window": time_window,
        "address": "14 Lavelle Road, Heritage Atelier, Bengaluru" if delivery_type == "In-Atelier Pickup" else address,
        "courier_name": (data.get("courier_name") or "Unassigned").strip(),
        "tracking_code": generate_tracking_code(),
        "status": "Scheduled",
        "instructions": instructions,
        "created_at": now_iso(),
    }
    store.put_item("deliveries", delivery)

    notif = notifier.publish(
        event_type="DELIVERY_SCHEDULED",
        subject=f"Delivery Scheduled — {delivery['tracking_code']}",
        message=f"{delivery_type} scheduled for order {order['order_code']} on {delivery_date} ({time_window}). Tracking code: {delivery['tracking_code']}.",
        recipient=order.get("customer_email", user["email"]),
    )
    return jsonify({"message": "Delivery scheduled successfully.", "delivery": delivery, "notification": notif}), 201


@app.route("/api/deliveries/<delivery_id>", methods=["PUT"])
@login_required
@api_error_handler
def api_deliveries_update(delivery_id: str) -> Any:
    user = current_user()
    assert user is not None
    existing = store.get_by_pk("deliveries", delivery_id)
    if not existing:
        return jsonify({"error": "Delivery record not found."}), 404
    if user.get("role") != "admin" and existing.get("customer_id") != user["user_id"]:
        return jsonify({"error": "Not authorized to modify this delivery."}), 403

    data = request.get_json(silent=True) or {}
    updated = copy.deepcopy(existing)
    status_changed = False

    if "delivery_date" in data:
        nd = str(data["delivery_date"]).strip()
        if not is_valid_date(nd):
            raise ValueError("Invalid delivery date.")
        updated["delivery_date"] = nd
    if "time_window" in data and data["time_window"] in DELIVERY_WINDOWS:
        updated["time_window"] = data["time_window"]
    if "delivery_type" in data and data["delivery_type"] in DELIVERY_TYPES:
        updated["delivery_type"] = data["delivery_type"]
    if "address" in data and str(data["address"]).strip():
        updated["address"] = str(data["address"]).strip()
    if "instructions" in data:
        updated["instructions"] = str(data["instructions"]).strip()
    if "courier_name" in data and user.get("role") == "admin":
        updated["courier_name"] = str(data["courier_name"]).strip() or "Unassigned"
    if "status" in data:
        ns = str(data["status"]).strip()
        if ns not in DELIVERY_STATUSES:
            raise ValueError("Invalid delivery status.")
        if user.get("role") != "admin" and ns != "Cancelled":
            return jsonify({"error": "Only atelier staff can update dispatch status."}), 403
        if ns != existing.get("status"):
            updated["status"] = ns
            status_changed = True

    store.replace_item("deliveries", existing, updated)

    # Sync linked order stage on dispatch / delivery completion
    if status_changed and updated["status"] in ("In Transit", "Delivered"):
        linked_order = store.get_by_pk("orders", updated["order_id"])
        if linked_order:
            target_stage = "Out for Delivery" if updated["status"] == "In Transit" else "Delivered"
            if linked_order.get("status") != target_stage:
                linked_order["status"] = target_stage
                history = list(linked_order.get("stage_history", []))
                history.append(
                    {
                        "stage": target_stage,
                        "timestamp": now_iso(),
                        "note": f"Synced from delivery {updated['tracking_code']} ({updated['delivery_type']}).",
                    }
                )
                linked_order["stage_history"] = history
                store.put_item("orders", linked_order)

    linked_order_email = user["email"]
    lo = store.get_by_pk("orders", updated["order_id"])
    if lo and lo.get("customer_email"):
        linked_order_email = lo["customer_email"]

    notif = notifier.publish(
        event_type="DELIVERY_STATUS_CHANGED",
        subject=f"Delivery {updated['status']} — {updated['tracking_code']}",
        message=f"Delivery {updated['tracking_code']} for order {updated['order_code']} is now {updated['status']} (date: {updated['delivery_date']}, window: {updated['time_window']}).",
        recipient=linked_order_email,
    )
    return jsonify({"message": "Delivery updated.", "delivery": updated, "notification": notif})


@app.route("/api/deliveries/<delivery_id>", methods=["DELETE"])
@login_required
@api_error_handler
def api_deliveries_delete(delivery_id: str) -> Any:
    user = current_user()
    assert user is not None
    existing = store.get_by_pk("deliveries", delivery_id)
    if not existing:
        return jsonify({"error": "Delivery record not found."}), 404
    if user.get("role") != "admin" and existing.get("customer_id") != user["user_id"]:
        return jsonify({"error": "Not authorized to delete this delivery."}), 403
    store.delete_item("deliveries", existing)
    return jsonify({"message": "Delivery cancelled and removed."})


# ---------------------------------------------------------------------------
# API: Notifications (Amazon SNS Log) & Dashboard KPIs
# ---------------------------------------------------------------------------


@app.route("/api/notifications", methods=["GET"])
@login_required
@api_error_handler
def api_notifications_list() -> Any:
    user = current_user()
    assert user is not None
    items = store.list_items("notifications")
    if user.get("role") != "admin":
        items = [n for n in items if n.get("recipient") == user["email"]]
    items.sort(key=lambda n: n.get("created_at", ""), reverse=True)
    return jsonify({"notifications": items[:50], "mode": store.mode, "sns_topic_arn": SNS_TOPIC_ARN or None})


@app.route("/api/notifications/test", methods=["POST"])
@admin_required
@api_error_handler
def api_notifications_test() -> Any:
    user = current_user()
    assert user is not None
    data = request.get_json(silent=True) or {}
    recipient = (data.get("recipient") or user["email"]).strip()
    message = (data.get("message") or "This is a test notification from TailorBooking verifying the Amazon SNS notification pipeline.").strip()
    notif = notifier.publish(
        event_type="TEST_NOTIFICATION",
        subject="TailorBooking SNS Verification Test",
        message=message,
        recipient=recipient,
    )
    return jsonify({"message": "Notification dispatched.", "notification": notif})


@app.route("/api/stats", methods=["GET"])
@admin_required
@api_error_handler
def api_stats() -> Any:
    orders = store.list_items("orders")
    appointments = store.list_items("appointments")
    deliveries = store.list_items("deliveries")
    services = store.list_items("services")
    notifications = store.list_items("notifications")
    users = [u for u in store.list_items("users") if u.get("role") == "customer"]

    active_orders = [o for o in orders if o.get("status") not in ("Delivered", "Cancelled")]
    revenue = sum(float(o.get("price", 0)) for o in orders if o.get("status") != "Cancelled")
    upcoming_appointments = [a for a in appointments if a.get("status") in ("Pending", "Confirmed")]
    pending_deliveries = [d for d in deliveries if d.get("status") in ("Scheduled", "Picked Up", "In Transit")]

    stage_breakdown = {s: 0 for s in ORDER_STAGES}
    for o in orders:
        if o.get("status") in stage_breakdown:
            stage_breakdown[o["status"]] += 1

    return jsonify(
        {
            "kpis": {
                "active_orders": len(active_orders),
                "total_orders": len(orders),
                "upcoming_appointments": len(upcoming_appointments),
                "pending_deliveries": len(pending_deliveries),
                "total_revenue": round(revenue, 2),
                "catalog_services": len(services),
                "customers": len(users),
                "notifications_sent": len(notifications),
            },
            "stage_breakdown": stage_breakdown,
            "mode": store.mode,
        }
    )


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    host = os.environ.get("FLASK_HOST", "127.0.0.1")
    port = int(os.environ.get("FLASK_PORT", "5000"))
    debug = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    logger.info("Starting TailorBooking on http://%s:%d [mode=%s]", host, port, store.mode)
    app.run(host=host, port=port, debug=debug)
