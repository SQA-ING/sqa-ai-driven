# SQA AI-Driven ⚡ Mining Inspection System

<div align="center">

**AI-powered QA inspection platform for mining projects — Built on Google Cloud + Gemini 2.5 Flash**

[![Live Demo](https://img.shields.io/badge/🚀_Live_Demo-Cloud_Run-4285F4?style=for-the-badge)](https://sqa-ai-driven-856018917787.us-central1.run.app)
[![Google Cloud](https://img.shields.io/badge/Google_Cloud-Cloud_Run-4285F4?style=flat-square&logo=google-cloud)](https://cloud.google.com/run)
[![Gemini](https://img.shields.io/badge/Gemini-2.5_Flash-8B5CF6?style=flat-square&logo=google)](https://ai.google.dev)
[![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=flat-square&logo=python)](https://python.org)
[![Flask](https://img.shields.io/badge/Flask-3.x-000000?style=flat-square&logo=flask)](https://flask.palletsprojects.com)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Cloud_SQL-336791?style=flat-square&logo=postgresql)](https://cloud.google.com/sql)

</div>

---

## 🎯 The Problem

Mining projects like **BHP Spence** and **CODELCO** process hundreds of Purchase Order (OC) inspection reports monthly. Traditional QA inspection is:

- 🐌 **Slow** — 2–4 hours per PDF report reviewed manually by engineers
- ⚠️ **Inconsistent** — Different inspectors interpret norms differently (ASME B31.3, AWS D1.1, API 600)
- 🔥 **Reactive** — Non-conformances (NCRs) discovered after materials arrive on-site
- 📊 **Disconnected** — No real-time visibility across suppliers, projects, or field inspectors

> **Cost of a late NCR in a mining project: up to $150,000 USD in downtime and rework.**

---

## 💡 The Solution

SQA AI-Driven automates the entire inspection workflow using **Gemini 2.5 Flash** as the core intelligence:

```
Inspector uploads PDF  →  Gemini analyzes in seconds  →  Score + NCR auto-generated
                                    ↓
                     Real-time dashboard for supervisors
                                    ↓
                     SQA Agent answers technical queries
```

---

## 🏗️ Architecture

```
┌─────────────────────────────────────────────────────────┐
│                    Google Cloud Run                      │
│  ┌──────────────┐   ┌─────────────────┐                 │
│  │  Flask App   │   │  Gemini 2.5     │                 │
│  │  (Python)    │──▶│  Flash API      │                 │
│  └──────┬───────┘   └─────────────────┘                 │
│         │                                               │
│  ┌──────▼───────┐   ┌─────────────────┐                 │
│  │  Cloud SQL   │   │  Cloud Storage  │                 │
│  │  PostgreSQL  │   │  (PDF files)    │                 │
│  └──────────────┘   └─────────────────┘                 │
└─────────────────────────────────────────────────────────┘
         │                    │
    MCP Elasticsearch    MCP MongoDB
    (ASME/AWS/API norms)  (Agent audit)
```

---

## ✨ Key Features

### 🤖 AI-Powered PDF Analysis
Upload any inspection report PDF → Gemini reads it, extracts fields, calculates a **0–100 compliance score**, and flags non-conformances in seconds.

### 📋 OC Inspection Workflow
Full lifecycle management: create Inspection Orders (OC) → assign to field inspectors → mobile-friendly digital checklist → automatic report generation with scoring.

### 💬 SQA Conversational Agent
Real-time AI agent with tool calling. Ask *"Which suppliers have the most NCRs this month?"* or *"What does ASME B31.3 say about weld inspection?"* — the agent queries the DB and normative index to answer.

### 🔍 Visual AI Analysis
Upload photos from the field → Gemini identifies visible defects, references applicable norms, and suggests corrective actions.

### 📊 Executive Dashboard
Real-time KPIs: total inspections, approval rate, open alerts, confidence scores, 30-day trend charts, and supplier quality rankings.

### 📄 Automatic NCR Generation
When an inspection is rejected, the system auto-generates a **Non-Conformance Report PDF** ready to send to the supplier.

### 🌐 Bilingual (ES/EN)
Full Spanish/English toggle across all pages and AI responses, including exported PDF reports.

---

## 🚀 Quick Start

### Prerequisites
- Python 3.11+
- PostgreSQL (or Google Cloud SQL)
- Google Cloud project with Gemini API enabled

### Local Setup

```bash
# 1. Clone the repo
git clone https://github.com/djmaxvargas/sqa-ai-driven.git
cd sqa-ai-driven

# 2. Create virtual environment
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure environment
cp .env.example .env
# Edit .env with your credentials

# 5. Run
python app.py
```

Visit `http://localhost:5000`

**Demo credentials:**
- Email: `admin@sqaingenieros.com`
- Password: `Admin2026.`

---

## ☁️ Deploy to Google Cloud Run

```bash
gcloud run deploy sqa-ai-driven \
  --source . \
  --project=YOUR_PROJECT_ID \
  --region=us-central1 \
  --platform=managed \
  --allow-unauthenticated \
  --add-cloudsql-instances=YOUR_INSTANCE_CONNECTION_NAME \
  --memory=1Gi \
  --cpu=1 \
  --timeout=120
```

---

## 🗂️ Project Structure

```
sqa-ai-driven/
├── app.py                    # Main Flask app + all API routes
├── agente_sqa.py             # SQA conversational agent (tool calling)
├── agente_activador.py       # ACTIVATOR agent (inspection tracking)
├── db_manager.py             # PostgreSQL data access layer
├── reporte_ejecutivo.py      # Executive PDF report generator (bilingual)
├── ncr_generator.py          # Auto NCR PDF generation
├── score_proveedor.py        # Supplier quality scoring algorithm
├── storage_gcs.py            # Google Cloud Storage integration
├── mcp_elastic.py            # MCP Elasticsearch (normative search)
├── mcp_mongo.py              # MCP MongoDB (agent audit log)
├── requirements.txt
├── Dockerfile
├── .env.example              # Environment variables template
├── templates/
│   ├── base.html             # Base layout + nav + i18n system
│   ├── supervisor.html       # Main dashboard
│   ├── ordenes.html          # OC management
│   ├── checklist.html        # Mobile inspector checklist
│   ├── agente.html           # SQA Agent chat interface
│   ├── foto_analisis.html    # Visual AI analysis
│   ├── admin_usuarios.html   # User + project management
│   ├── trabajador.html       # Inspector report view
│   └── login.html            # Bilingual login
└── static/
```

---

## 🛠️ Tech Stack

| Layer | Technology |
|---|---|
| **AI/ML** | Gemini 2.5 Flash (PDF analysis, chat, vision) |
| **Backend** | Python 3.11, Flask 3.x |
| **Database** | PostgreSQL 15 on Google Cloud SQL |
| **File Storage** | Google Cloud Storage |
| **Deploy** | Google Cloud Run (serverless containers) |
| **PDF Generation** | ReportLab |
| **Normative Search** | Elasticsearch 9.4 via MCP |
| **Agent Audit** | MongoDB Atlas via MCP |
| **Notifications** | Slack Webhooks |
| **Frontend** | Vanilla JS, Chart.js, custom CSS design system |

---

## 📈 Impact & ROI

Based on **Pares & Álvarez** (mining inspection firm) real operational data:

| Metric | Before | After | Improvement |
|---|---|---|---|
| Report processing time | 2–4 hours | **< 30 seconds** | **99% faster** |
| NCR detection rate | ~60% | **~94%** | +57% |
| Manual audit hours/month | 160 hrs | **12 hrs** | -93% |
| Estimated monthly savings | — | **$47,000 USD** | — |

---

## 🔐 Roles & Permissions

| Role | Access |
|---|---|
| **Inspector** | Upload reports, fill checklists, view own results |
| **Supervisor** | Full dashboard, all reports, alerts |
| **Admin** | User management, project management, all features |
| **Superadmin** | Full system access (hidden from other roles) |

---

## 🤝 Built For

**Google Cloud Rapid Agent Hackathon 2026**

Developed for **SQA Ingenieros Consultores** — a Chilean mining inspection firm operating in BHP Spence, CODELCO, and Antofagasta Minerals projects.

---

## 📝 License

MIT License

---

<div align="center">
  <sub>Built with ❤️ using Gemini 2.5 Flash + Google Cloud Run + PostgreSQL</sub>
</div>
