# TailorBooking

**Cloud-Based Tailoring Appointment, Order Management, and Delivery Scheduling System Using Flask and AWS**

TailorBooking is a full-stack web application built with **Python (Flask)**, **Boto3**, **Amazon DynamoDB**, **Amazon SNS**, **AWS IAM Roles (EC2 Instance Profiles)**, and a modern responsive HTML5/CSS3/JavaScript interface. It runs out of the box in **Local Demo Mode** using persistent JSON storage (`instance/demo_data.json`) and seamlessly switches to **AWS Mode** on EC2 with zero code changes or hardcoded credentials.

**Live Demo (Vercel):** [https://tailor-booking.vercel.app](https://tailor-booking.vercel.app)

---

## 1. Project Overview & Problem Statement

Traditional tailoring studios rely on paper registers and manual phone calls to coordinate fitting appointments, body measurements, garment production stages, and courier deliveries—leading to double-booked tailors, misplaced measurements, missed deadlines, and anxious customers.

**TailorBooking** digitizes the entire bespoke atelier lifecycle:
- **Appointments:** In-atelier or doorstep home-visit bookings with live slot conflict prevention.
- **Measurement Vault:** Reusable body measurement profiles linked directly to custom orders.
- **Order Pipeline:** End-to-end 8-stage garment tracking (`Order Placed` → `Fabric Cut` → `Stitching` → `First Fitting` → `Finishing` → `Ready` → `Out for Delivery` → `Delivered`).
- **Delivery Scheduling:** White-glove courier windows, in-atelier pickup, tracking codes, and automatic order stage sync.
- **Notifications:** Event-driven **Amazon SNS** alerts (simulated locally when running in Local Demo Mode).

---

## 2. Key Features

- **Editorial Atelier Storefront (`/`)** — Responsive landing page, signature catalog preview, 4-step workflow guide, master cutters showcase, and public order tracking bar.
- **Filterable Service Catalog (`/services`)** — Search, category filters (`Bespoke Suits`, `Occasion & Ethnic`, `Shirts & Trousers`, `Alterations`), sorting, and fabric detail modal.
- **Appointment Booking & Management (`/appointments`)** — Live slot availability per tailor & date, double-booking prevention (`HTTP 409`), in-atelier vs. doorstep home visit toggle, reschedule modal, cancel/confirm/complete workflows.
- **Orders & Measurement Vault (`/orders`)** — Commission new bespoke garments linked to saved measurement profiles, track progress via an 8-stage visual stepper, and perform full CRUD on reusable body measurement profiles (`inches` or `cm`).
- **Delivery & Pickup Scheduling (`/deliveries`)** — Book white-glove courier, standard garment courier, or in-atelier pickup windows; track codes (`TBD-YYYY-XXXX`); reschedule windows; auto-sync linked order status on dispatch/delivery.
- **Atelier Operations Console (`/atelier`)** — Role-protected admin workspace with live KPIs, order stage distribution chart, runtime cloud health panel, order stage management table, service catalog CRUD, and Amazon SNS notification audit feed with test alert dispatch.
- **Authentication & RBAC (`/login`)** — Salted password hashing via `Werkzeug`, HTTP-only session cookies, customer self-registration, and role-based access control (`customer` vs. `admin`).

### Demo Accounts (Seeded Automatically)

| Role | Email | Password |
| :--- | :--- | :--- |
| **Customer** | `ananya@example.com` | `Tailor@123` |
| **Customer** | `rohan@example.com` | `Tailor@123` |
| **Atelier Admin** | `admin@tailorbooking.in` | `Atelier@123` |

---

## Screenshots

| Homepage Hero & Navigation | Quick Order Tracker & Signature Catalog |
| :---: | :---: |
| ![TailorBooking Homepage Hero](images/Screenshot%202026-12-23%20161316.png) | ![Quick Order Tracker and Signature Catalog](images/Screenshot%202026-12-23%20161402.png) |
| **Featured Tailoring Services** | **Four-Step Atelier Journey** |
| ![Featured Tailoring Services Cards](images/Screenshot%202026-12-23%20161426.png) | ![Four-Step Atelier Journey](images/Screenshot%202026-12-23%20161449.png) |
| **Concierge Delivery Showcase** | **Master Cutters Showcase** |
| ![Concierge Delivery and Pickup Scheduling](images/Screenshot%202026-12-23%20161510.png) | ![Master Cutters Showcase](images/Screenshot%202026-12-23%20161525.png) |
| **Call-to-Action Banner** | **Footer & Cloud Architecture Summary** |
| ![Begin Your Commission CTA Banner](images/Screenshot%202026-12-23%20161544.png) | ![Footer and Cloud Architecture](images/Screenshot%202026-12-23%20161619.png) |

---

## 3. Technology Stack

| Layer | Technology |
| :--- | :--- |
| **Backend** | Python 3.12, Flask 3.1.0, Werkzeug 3.1.3 (single file: `app.py`) |
| **AWS SDK** | Boto3 1.35.99, Botocore 1.35.99 (default credential provider chain) |
| **Database** | Amazon DynamoDB (AWS Mode) / Persistent JSON (`instance/demo_data.json`, Local Demo Mode) |
| **Notifications** | Amazon SNS (AWS Mode) / Simulated Audit Log (Local Demo Mode) |
| **Compute & Security** | Amazon EC2 (Gunicorn), AWS IAM Roles & EC2 Instance Profiles |
| **Frontend** | HTML5, Vanilla CSS3, Vanilla JavaScript (zero heavy JS build step) |

---

## 4. Project Folder Structure

```text
TailorBooking/
├── app.py                        # Single-file Flask backend (routes, APIs, DynamoDB, SNS, LocalJSONStore)
├── requirements.txt              # Python dependencies
├── vercel.json                   # Vercel serverless routing config
├── .env.example                  # Non-secret environment variable template
├── .gitignore                    # Git ignore rules
├── README.md                     # Architecture, setup, and EC2 deployment guide
│
├── images/                       # Application screenshots used in README.md
│
├── deploy/
│   ├── iam-policy.json           # Least-privilege IAM policy for EC2 instance profile
│   └── create-aws-resources.sh   # AWS CLI provisioning script for DynamoDB & SNS
│
├── templates/
│   ├── base.html                 # Shared layout, nav, mode indicator, footer
│   ├── index.html                # Storefront homepage & public order tracker
│   ├── services.html             # Filterable catalog & detail modal
│   ├── appointments.html         # Appointment booking & slot availability
│   ├── orders.html               # Order management & measurement vault
│   ├── deliveries.html           # Delivery & pickup scheduling
│   ├── atelier.html              # Admin operations & SNS notification console
│   └── login.html                # Split-screen Sign In & Registration
│
├── static/
│   ├── css/style.css             # Custom atelier design system & responsive rules
│   ├── js/script.js              # API client, UI helpers, modals, toasts, stepper
│   └── images/                   # Bespoke editorial photography assets
│
└── instance/
    └── demo_data.json            # Auto-created persistent local demo database
```

---

## 5. Application Architecture

```mermaid
flowchart LR
    U[Customer / Atelier Admin Browser] -->|HTTPS / HTTP| EC2[Amazon EC2: Nginx + Gunicorn + Flask app.py]
    EC2 -->|IAM Instance Profile| IAM[AWS IAM Role: Least Privilege]
    IAM --> DDB[(Amazon DynamoDB: 7 Tables)]
    IAM --> SNS[Amazon SNS: TailorBookingNotifications]
    SNS --> SUB[Email / SMS Subscribers]
    EC2 -.->|Local Demo Fallback| JSON[(instance/demo_data.json)]
```

### AWS Mode vs. Local Demo Mode

Controlled via the `APP_MODE` environment variable:
- `auto` *(default)*: Attempts to reach Amazon DynamoDB via Boto3's default credential chain. If credentials or tables are unavailable, cleanly logs the reason and runs in **Local Demo Mode** using `instance/demo_data.json`.
- `aws`: Strictly enforces Amazon DynamoDB and fails fast on startup if unreachable.
- `local`: Forces persistent local JSON storage (`instance/demo_data.json`) and simulated SNS notifications.

---

## 6. Amazon DynamoDB Table Design

All 7 tables use `PAY_PER_REQUEST` (on-demand) billing and are configured via environment variables:

| Env Var | Default Table Name | Partition Key (HASH) | Sort Key (RANGE) | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `DDB_USERS_TABLE` | `TailorUsers` | `user_id` (S) | — | Customer & admin accounts (hashed passwords) |
| `DDB_SERVICES_TABLE` | `TailorServices` | `service_id` (S) | — | Tailoring services, pricing, fabrics, turnaround |
| `DDB_APPOINTMENTS_TABLE` | `TailorAppointments` | `appointment_id` (S) | `scheduled_date` (S) | Fitting bookings (supports rescheduling SK swap) |
| `DDB_MEASUREMENTS_TABLE` | `TailorMeasurements` | `customer_id` (S) | `profile_id` (S) | Reusable body measurement profiles |
| `DDB_ORDERS_TABLE` | `TailorOrders` | `order_id` (S) | `created_at` (S) | Bespoke orders, stage history, linked profile |
| `DDB_DELIVERIES_TABLE` | `TailorDeliveries` | `delivery_id` (S) | `delivery_date` (S) | Pickup/delivery windows, tracking codes |
| `DDB_NOTIFICATIONS_TABLE` | `TailorNotifications` | `notification_id` (S) | `created_at` (S) | Audit log of published/simulated SNS alerts |

### Create Tables & SNS Topic via AWS CLI

```bash
chmod +x deploy/create-aws-resources.sh
AWS_REGION=ap-south-1 ./deploy/create-aws-resources.sh
```

---

## 7. IAM Role & Security Requirements

TailorBooking **never** hardcodes `AWS_ACCESS_KEY_ID` or `AWS_SECRET_ACCESS_KEY`. It relies exclusively on Boto3's default credential provider chain (IAM EC2 Instance Profile on AWS).

1. Open [deploy/iam-policy.json](deploy/iam-policy.json) and replace `${AWS_REGION}` and `${AWS_ACCOUNT_ID}` with your actual region and 12-digit AWS Account ID.
2. In **AWS IAM**, create a Role with trusted entity **EC2**.
3. Attach a custom policy using the updated `deploy/iam-policy.json` (grants least-privilege DynamoDB CRUD and `sns:Publish` only on TailorBooking resources).
4. Attach the IAM Role (Instance Profile) to your EC2 instance.

---

## 8. Amazon SNS Notification Events

When `SNS_TOPIC_ARN` is set in AWS mode, TailorBooking publishes real messages via `sns.publish()` with `event_type` and `recipient` attributes. In Local Demo Mode, alerts are printed to logs and persisted in `instance/demo_data.json`.

| Event Type | Trigger |
| :--- | :--- |
| `CUSTOMER_REGISTERED` | New customer completes registration |
| `APPOINTMENT_BOOKED` | New in-atelier or doorstep fitting booked |
| `APPOINTMENT_UPDATED` | Appointment rescheduled, confirmed, completed, or cancelled |
| `ORDER_CREATED` | New bespoke tailoring order submitted |
| `ORDER_STATUS_CHANGED` | Order advances through production stages |
| `DELIVERY_SCHEDULED` | Courier pickup/delivery window booked |
| `DELIVERY_STATUS_CHANGED` | Delivery rescheduled, dispatched, delivered, or cancelled |
| `TEST_NOTIFICATION` | Admin sends verification alert from Atelier Console |

---

## 9. Environment Variables (Non-Secret)

Copy `.env.example` to `.env` or export in your shell/systemd service:

```bash
APP_MODE=auto                 # auto | aws | local
FLASK_HOST=127.0.0.1
FLASK_PORT=5000
FLASK_DEBUG=false
FLASK_SECRET_KEY=replace-with-random-64-char-secret
AWS_REGION=ap-south-1
DDB_USERS_TABLE=TailorUsers
DDB_SERVICES_TABLE=TailorServices
DDB_APPOINTMENTS_TABLE=TailorAppointments
DDB_MEASUREMENTS_TABLE=TailorMeasurements
DDB_ORDERS_TABLE=TailorOrders
DDB_DELIVERIES_TABLE=TailorDeliveries
DDB_NOTIFICATIONS_TABLE=TailorNotifications
SNS_TOPIC_ARN=arn:aws:sns:ap-south-1:<ACCOUNT_ID>:TailorBookingNotifications
```

---

## 10. Local Installation & Execution

```bash
# 1. Create and activate virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Run TailorBooking (auto-seeds instance/demo_data.json on first start)
python app.py
```

Open **http://127.0.0.1:5000** in your browser.

---

## 11. AWS EC2 Deployment Steps

1. **Launch EC2:** Ubuntu 24.04 LTS (`t3.small` or `t2.micro`). Allow inbound Security Group rules for SSH (22, your IP) and HTTP (80) / HTTPS (443) or port 5000 for testing.
2. **Attach IAM Instance Profile:** Assign the TailorBooking EC2 IAM Role created in Section 7.
3. **Provision DynamoDB & SNS:** Run `deploy/create-aws-resources.sh` and subscribe your email/SMS to the created SNS Topic.
4. **Install App & Dependencies on EC2:**
   ```bash
   sudo apt-get update && sudo apt-get install -y python3-venv python3-pip git
   git clone <your-repo-url> /opt/tailorbooking
   cd /opt/tailorbooking
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
5. **Configure `.env`** with `APP_MODE=aws`, `AWS_REGION`, `SNS_TOPIC_ARN`, and a secure `FLASK_SECRET_KEY`.
6. **Run with Gunicorn:**
   ```bash
   .venv/bin/gunicorn --workers 3 --bind 0.0.0.0:5000 app:app
   ```
   *(For production, run Gunicorn under `systemd` behind Nginx with TLS via Certbot.)*

---

## 12. Vercel Deployment (Serverless)

TailorBooking includes [vercel.json](vercel.json) and automatic `/tmp` fallback in `app.py` for Vercel's read-only filesystem:

1. Push this repository to GitHub.
2. Go to [vercel.com/new](https://vercel.com/new) and import the `TailorBooking` repository.
3. Keep the default settings (Vercel detects `vercel.json` and `app.py` automatically).
4. Add environment variables in **Project Settings → Environment Variables**:
   - `APP_MODE=local` *(for quick live demo)* or `APP_MODE=aws` *(for persistent DynamoDB + SNS)*
   - `FLASK_SECRET_KEY=<random-64-char-string>`
   - *(If using AWS mode)* `AWS_REGION`, `SNS_TOPIC_ARN`, and DynamoDB table names (`DDB_*_TABLE`)
5. Click **Deploy**.

> **Note:** On Vercel in `local` mode, `/tmp/tailorbooking_instance/demo_data.json` is ephemeral (resets across serverless cold starts). For permanent production persistence, configure Amazon DynamoDB (`APP_MODE=aws`) or host on Amazon EC2.

---

## 13. Key REST API Endpoints

| Method | Endpoint | Access | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/health` | Public | Runtime mode (`aws`/`local`), storage backend, SNS status |
| `POST` | `/api/auth/register` · `/login` · `/logout` | Public | Account creation and session auth |
| `GET` | `/api/services` | Public | List/filter/sort tailoring catalog |
| `POST/PUT/DELETE` | `/api/services` · `/api/services/<id>` | Admin | Manage tailoring service catalog |
| `GET` | `/api/appointments/availability` | Public | Live booked/open slots for tailor & date |
| `GET/POST/PUT/DELETE` | `/api/appointments` · `/api/appointments/<id>` | Auth | Appointment CRUD + conflict check + SNS |
| `GET/POST/PUT/DELETE` | `/api/measurements` · `/api/measurements/<id>` | Auth | Measurement profile CRUD |
| `GET` | `/api/orders/track/<order_code>` | Public | Track order stage & linked delivery |
| `GET/POST/PUT/DELETE` | `/api/orders` · `/api/orders/<id>` | Auth | Order CRUD & stage updates + SNS |
| `GET/POST/PUT/DELETE` | `/api/deliveries` · `/api/deliveries/<id>` | Auth | Delivery scheduling & order sync + SNS |
| `GET` | `/api/notifications` | Auth | Notification audit log |
| `POST` | `/api/notifications/test` | Admin | Send test SNS notification |
| `GET` | `/api/stats` | Admin | KPI totals and stage distribution |

---

## 14. Testing Verification

Tested locally against the running Flask server (`APP_MODE=local`):
- All 7 HTML routes, CSS, JS, and 7 bespoke image assets return `HTTP 200`.
- Full E2E CRUD workflows verified across auth, services, appointments (including double-booking `HTTP 409` conflict rejection and composite sort-key rescheduling), measurements, orders, deliveries (including order stage sync), and simulated SNS alerts (**39/39 checks passed**).
- Data persistence verified across server restarts via `instance/demo_data.json`.
- Real AWS DynamoDB and SNS calls require provisioning the tables/topic in an AWS account with the attached IAM role and have **not** been executed against live AWS infrastructure in this local sandbox.
