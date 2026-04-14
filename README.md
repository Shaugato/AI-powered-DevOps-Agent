# Autonomous Cloud Platform

An AI-powered DevOps advisory agent that analyzes your application requirements, inspects your codebase, validates your AWS environment in read-only mode, and produces a comprehensive **Architecture Plan Pack** -- including infrastructure blueprints, cost estimates, compliance checks, Terraform drafts, Mermaid diagrams, and deployment workflows.

Built with a **FastAPI** backend, a **React** dashboard, and optional persistence via **PostgreSQL** (with pgvector) and **Redis**.

---

## Table of Contents

- [Features](#features)
- [Architecture Overview](#architecture-overview)
- [Prerequisites](#prerequisites)
- [Quick Start](#quick-start)
- [Detailed Setup](#detailed-setup)
  - [1. Clone the Repository](#1-clone-the-repository)
  - [2. Backend (Python API)](#2-backend-python-api)
  - [3. Frontend (React Dashboard)](#3-frontend-react-dashboard)
  - [4. Local Infrastructure (Optional)](#4-local-infrastructure-optional)
- [Environment Variables Reference](#environment-variables-reference)
- [API Keys and External Services](#api-keys-and-external-services)
  - [OpenAI API Key (Optional)](#openai-api-key-optional)
  - [AWS Credentials (Optional)](#aws-credentials-optional)
  - [Google OIDC (Optional)](#google-oidc-optional)
- [How It Works](#how-it-works)
- [API Endpoints](#api-endpoints)
- [Running Tests](#running-tests)
- [Bounded Deployment Execution](#bounded-deployment-execution)
- [Project Structure](#project-structure)
- [Troubleshooting](#troubleshooting)
- [License](#license)

---

## Features

- **Conversational assistant** that guides you through requirement gathering, repo inspection, and AWS onboarding
- **Deep repository analysis** via shallow Git clone (GitHub URLs or local paths)
- **AWS read-only discovery** through an assumed IAM role (STS, Cost Explorer, S3, CloudFront, VPC, ECS, RDS, ElastiCache, Lambda)
- **AI-powered requirement extraction** via OpenAI with a heuristic fallback when no key is provided
- **Architecture Plan Pack** generation with scored decision records, cost estimates, compliance checks, and Terraform drafts
- **Voice input/output** using OpenAI transcription and text-to-speech models
- **Built-in evaluation harness** for benchmarking advisory quality
- **Bounded deployment execution** -- `plan` mode is always safe; `apply` mode is gated behind explicit approval
- **Optional persistence** with PostgreSQL/pgvector for sessions and knowledge retrieval, and Redis for real-time progress streaming
- **OIDC / Google SSO** support with role-based access control, plus a demo auth mode for local development

---

## Architecture Overview

```
┌─────────────────────┐       ┌──────────────────────────────────┐
│   React Dashboard   │◄─────►│        FastAPI Backend           │
│   (apps/web)        │  HTTP │        (apps/api)                │
│   Vite + TypeScript │  & WS │                                  │
└─────────────────────┘       │  ┌─────────────┐ ┌────────────┐ │
                              │  │ Advisory     │ │ Deployment │ │
                              │  │ Orchestrator │ │ Execution  │ │
                              │  └──────┬───────┘ └─────┬──────┘ │
                              │         │               │        │
                              │  ┌──────▼───────────────▼──────┐ │
                              │  │  Domain Logic               │ │
                              │  │  (architecture, costing,    │ │
                              │  │   compliance, terraform,    │ │
                              │  │   diagrams, knowledge)      │ │
                              │  └──────┬──────────────────────┘ │
                              │         │                        │
                              │  ┌──────▼──────────────────────┐ │
                              │  │  Runtime Integrations       │ │
                              │  │  (OpenAI, AWS/boto3, Git,   │ │
                              │  │   PostgreSQL, Redis)        │ │
                              │  └─────────────────────────────┘ │
                              └──────────────────────────────────┘
```

---

## Prerequisites

| Tool | Version | Required? | Notes |
|------|---------|-----------|-------|
| **Python** | 3.11+ | Yes | Backend API |
| **Node.js** | 20+ | Yes | Frontend dashboard |
| **npm** | 10+ | Yes | Comes with Node.js |
| **Git** | Any recent | Yes | For repo analysis and cloning this project |
| **Docker + Docker Compose** | Any recent | Optional | For PostgreSQL/pgvector and Redis |
| **Terraform CLI** | 1.5+ | Optional | Only needed for deployment execution features |
| **AWS CLI** | v2 | Optional | Only if connecting your AWS account |

---

## Quick Start

If you just want to get the app running locally as fast as possible:

```bash
# 1. Clone the repo
git clone https://github.com/<your-username>/AI-powered-DevOps-Agent.git
cd AI-powered-DevOps-Agent

# 2. Copy the example environment file
cp .env.example .env

# 3. Set up the Python backend
python -m venv .venv

# On Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# On macOS/Linux:
# source .venv/bin/activate

pip install -e ./apps/api

# 4. Start the API server
uvicorn app.main:app --app-dir ./apps/api --reload

# 5. In a new terminal, install and start the frontend
npm install
npm run web:dev
```

Open **http://localhost:5173** in your browser. The app works immediately in **demo auth** mode with **heuristic** (non-AI) requirement extraction -- no API keys needed for a basic run.

---

## Detailed Setup

### 1. Clone the Repository

```bash
git clone https://github.com/<your-username>/AI-powered-DevOps-Agent.git
cd AI-powered-DevOps-Agent
```

### 2. Backend (Python API)

#### Create a virtual environment

**Windows (PowerShell):**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS / Linux:**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

#### Install dependencies

```bash
pip install -e ./apps/api
```

This installs FastAPI, Uvicorn, boto3, Pydantic, and all other Python dependencies declared in `apps/api/pyproject.toml`.

#### Configure environment variables

```bash
# Copy the example env file to the repo root
cp .env.example .env
```

Edit `.env` with your settings. At minimum, the defaults work for a local demo. See the [Environment Variables Reference](#environment-variables-reference) below for every option.

#### Start the API server

```bash
uvicorn app.main:app --app-dir ./apps/api --reload
```

The API will be available at **http://127.0.0.1:8000**. Verify with:

```bash
curl http://127.0.0.1:8000/health
# → {"status": "ok"}
```

### 3. Frontend (React Dashboard)

From the **repository root** (not `apps/web`):

```bash
npm install
npm run web:dev
```

This uses npm workspaces to install both `apps/web` and `packages/shared`, then starts the Vite dev server. Open **http://localhost:5173**.

The frontend expects the API at `http://127.0.0.1:8000` by default. To change it, edit `VITE_API_BASE_URL` in your root `.env` or create `apps/web/.env`:

```
VITE_API_BASE_URL=http://127.0.0.1:8000
```

### 4. Local Infrastructure (Optional)

PostgreSQL (with pgvector) and Redis enable persistent sessions, knowledge retrieval with vector search, and real-time progress streaming via WebSocket. Without them, the app falls back to in-memory storage.

```bash
docker compose -f ./infra/local-compose.yml up -d
```

This starts:
- **PostgreSQL 16 + pgvector** on port `5432` (user: `postgres`, password: `postgres`, database: `autocloud`)
- **Redis 7.2** on port `6379`

The database schema is auto-applied from `infra/postgres/init.sql` on first run.

Then update your `.env`:

```
DATABASE_URL=postgresql://postgres:postgres@localhost:5432/autocloud
REDIS_URL=redis://localhost:6379/0
SESSION_STORE_BACKEND=postgres
KNOWLEDGE_BACKEND=postgres
```

---

## Environment Variables Reference

Copy `.env.example` to `.env` and customize. All variables have sensible defaults.

### Core

| Variable | Default | Description |
|----------|---------|-------------|
| `API_PORT` | `8000` | Port for the FastAPI server |
| `VITE_API_BASE_URL` | `http://127.0.0.1:8000` | Backend URL the frontend uses |

### Authentication

| Variable | Default | Description |
|----------|---------|-------------|
| `AUTH_MODE` | `demo` | `demo` for local development (no login required), `oidc` for real auth |
| `OIDC_ISSUER_URL` | *(empty)* | OIDC provider URL, e.g., `https://accounts.google.com` |
| `OIDC_AUDIENCE` | *(empty)* | Your OAuth client ID |
| `OIDC_DEFAULT_ROLE` | `viewer` | Default role for authenticated users |
| `OIDC_ALLOWED_DOMAINS` | *(empty)* | Comma-separated list of allowed email domains |
| `OIDC_ADMIN_EMAILS` | *(empty)* | Comma-separated list of admin email addresses |
| `OIDC_ARCHITECT_EMAILS` | *(empty)* | Comma-separated list of architect email addresses |
| `OIDC_REVIEWER_EMAILS` | *(empty)* | Comma-separated list of reviewer email addresses |

### AI / OpenAI

| Variable | Default | Description |
|----------|---------|-------------|
| `AI_PROVIDER` | `heuristic` | `heuristic` for rule-based extraction (no API key needed), `openai` for AI-powered |
| `OPENAI_API_KEY` | *(empty)* | Your OpenAI API key -- required only if `AI_PROVIDER=openai` |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | OpenAI-compatible API base URL |
| `OPENAI_MODEL` | `gpt-5-mini` | Model used for requirement extraction and intelligence |
| `OPENAI_TIMEOUT_SECONDS` | `30` | Request timeout for OpenAI calls |
| `EMBEDDING_PROVIDER` | `auto` | `auto` uses OpenAI if key is set, otherwise skips embeddings |
| `EMBEDDING_MODEL` | `text-embedding-3-small` | Model for vector embeddings |
| `EMBEDDING_DIMENSIONS` | `8` | Embedding vector dimensions |
| `EMBEDDING_TIMEOUT_SECONDS` | `20` | Timeout for embedding requests |

### AWS

| Variable | Default | Description |
|----------|---------|-------------|
| `AWS_PROFILE_NAME` | *(empty)* | Named AWS CLI profile to use for credential chain |
| `AWS_DEFAULT_REGION` | `us-east-1` | Default AWS region |
| `AWS_ASSUME_ROLE_DURATION_SECONDS` | `900` | Duration for STS assume-role sessions |
| `ALLOW_CLOUD_MUTATION` | `false` | Set `true` to enable Terraform apply (dangerous -- leave `false` unless you know what you're doing) |
| `ALLOW_REMOTE_REPO_CLONE` | `true` | Allow the backend to clone remote Git repos for analysis |

### Persistence

| Variable | Default | Description |
|----------|---------|-------------|
| `DATABASE_URL` | *(empty)* | PostgreSQL connection string. When empty, in-memory storage is used |
| `REDIS_URL` | *(empty)* | Redis connection string. When empty, in-memory progress hub is used |
| `SESSION_STORE_BACKEND` | `auto` | `auto` uses Postgres if available, `postgres` to force it, `inmemory` to force in-memory |
| `KNOWLEDGE_BACKEND` | `auto` | `auto` uses Postgres if available, `postgres` to force it, `catalog` for built-in catalog only |
| `BOOTSTRAP_KNOWLEDGE_ON_STARTUP` | `true` | Pre-load knowledge catalog on API startup |

### Deployment Execution

| Variable | Default | Description |
|----------|---------|-------------|
| `DEPLOYMENT_PROVIDER` | `aws` | Cloud provider for deployment execution |
| `DEPLOYMENT_WORKDIR` | *(empty)* | Working directory for Terraform operations |

---

## API Keys and External Services

### OpenAI API Key (Optional)

The platform works **without** an OpenAI key -- it falls back to heuristic requirement extraction. To enable AI-powered features:

1. Create an account at [platform.openai.com](https://platform.openai.com)
2. Go to **API Keys** and create a new secret key
3. In your `.env`, set:
   ```
   AI_PROVIDER=openai
   OPENAI_API_KEY=sk-your-key-here
   ```
4. Restart the backend

**What OpenAI is used for:**
- Requirement extraction and intelligence from natural-language prompts
- Embedding generation for knowledge retrieval (vector search)
- Voice transcription (speech-to-text) and text-to-speech

**Cost:** Usage is billed by OpenAI per token/request. The default model (`gpt-5-mini`) is the most cost-efficient option.

### AWS Credentials (Optional)

AWS integration is **entirely optional** and operates in **read-only** mode by default. To connect your AWS account:

1. Install the [AWS CLI v2](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)
2. Configure a named profile: `aws configure --profile your-profile-name`
3. In your `.env`, set:
   ```
   AWS_PROFILE_NAME=your-profile-name
   ```
4. In the dashboard, provide a **read-only IAM role ARN** that the platform can assume

The platform discovers resources across STS, Cost Explorer, S3, CloudFront, VPC, ECS, RDS, ElastiCache, and Lambda using temporary read-only credentials.

**No AWS credentials are stored in the codebase.** They flow through the standard AWS SDK credential chain on your machine.

### Google OIDC (Optional)

For production-style authentication with Google Sign-In:

1. Create an OAuth 2.0 Client ID in the [Google Cloud Console](https://console.cloud.google.com/apis/credentials)
2. Set the authorized JavaScript origin to your frontend URL (e.g., `http://localhost:5173`)
3. In your `.env`, set:
   ```
   AUTH_MODE=oidc
   OIDC_ISSUER_URL=https://accounts.google.com
   OIDC_AUDIENCE=your-google-client-id.apps.googleusercontent.com
   ```

---

## How It Works

1. **Start a conversation** -- the assistant guides you through describing your application workload
2. **Inspect a repository** (optional) -- point it at a GitHub URL or local path; the platform clones and analyzes the codebase structure, dependencies, frameworks, and patterns
3. **Connect AWS** (optional) -- provide a read-only IAM role ARN; the platform performs non-destructive discovery across your account
4. **Generate a plan** -- the advisory engine produces an **Architecture Plan Pack** containing:
   - Normalized requirements with confidence scores
   - Architecture blueprint with scored decision records (compute, data, network)
   - Cost estimate with pricing sources and FinOps recommendations
   - Security findings and compliance inferences
   - Governance report with guardrail checks
   - Mermaid architecture diagram
   - Terraform draft bundle (downloadable as `.zip`)
   - Deployment workflow and observability plan
5. **Review and iterate** -- view the scored pack in the dashboard, download Terraform, or optionally execute a bounded deployment

---

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/health` | Health check |
| `GET` | `/system-profile` | Current system configuration |
| `GET` | `/me` | Current user profile |
| `POST` | `/assistant/conversations` | Start a new assistant conversation |
| `GET` | `/assistant/conversations/{id}` | Get conversation state |
| `POST` | `/assistant/conversations/{id}/messages` | Send a message |
| `POST` | `/assistant/conversations/{id}/repo-inspection` | Trigger repo analysis |
| `POST` | `/assistant/conversations/{id}/aws-connection` | Test AWS connection |
| `POST` | `/assistant/conversations/{id}/plan` | Generate architecture plan |
| `POST` | `/advisory-sessions` | Create a direct advisory session |
| `GET` | `/advisory-sessions/{id}` | Get session status |
| `GET` | `/advisory-sessions/{id}/artifacts` | Get the plan pack |
| `GET` | `/advisory-sessions/{id}/artifacts/terraform.zip` | Download Terraform bundle |
| `POST` | `/repo-inspections` | Standalone repo inspection |
| `POST` | `/aws-connections/test` | Test an AWS connection |
| `POST` | `/aws-onboarding/plan` | Generate AWS onboarding plan |
| `POST` | `/aws-onboarding/provision` | Provision a read-only IAM role |
| `GET` | `/evaluations/cases` | List benchmark cases |
| `POST` | `/evaluations/run` | Run evaluation benchmark |
| `POST` | `/deployments` | Create a deployment run |
| `GET` | `/deployments` | List deployment runs |
| `GET` | `/deployments/{id}` | Get a deployment run |
| `WS` | `/ws/advisory-sessions/{id}` | Real-time progress stream |

---

## Running Tests

```bash
# Activate your virtual environment first

# Compile check (syntax validation)
python -m compileall ./apps/api

# Run the test suite
python -m unittest discover -s ./apps/api/tests

# Frontend type check / lint
npm run web:lint
```

---

## Bounded Deployment Execution

The platform includes a deployment execution engine with safety gates:

- **`mode=plan`** -- materializes the Terraform bundle, runs `terraform init`, `terraform validate`, and `terraform plan`. Always safe, no cloud changes.
- **`mode=apply`** -- follows the plan path but requires both `ALLOW_CLOUD_MUTATION=true` in your environment **and** an explicit approval token. Without both, the apply is rejected.
- AWS is the only executable provider. GCP and Azure are represented through the provider abstraction but return explicit `unsupported` runs.

---

## Project Structure

```
AI-powered-DevOps-Agent/
├── apps/
│   ├── api/                        # FastAPI backend
│   │   ├── app/
│   │   │   ├── main.py             # Application entry point and routes
│   │   │   ├── config.py           # Settings loaded from environment
│   │   │   ├── contracts.py        # Pydantic request/response models
│   │   │   ├── domain/             # Core business logic
│   │   │   │   ├── architecture.py # Blueprint and decision engine
│   │   │   │   ├── costing.py      # Cost estimation and FinOps
│   │   │   │   ├── compliance.py   # Compliance and governance
│   │   │   │   ├── terraform.py    # Terraform draft generation
│   │   │   │   ├── diagram.py      # Mermaid diagram generation
│   │   │   │   ├── policy.py       # Guardrail policy checks
│   │   │   │   ├── delivery.py     # Deployment workflow planning
│   │   │   │   ├── knowledge.py    # Knowledge base domain models
│   │   │   │   ├── normalizer.py   # Requirement normalization
│   │   │   │   └── models.py       # Core domain models
│   │   │   └── runtime/            # External integrations
│   │   │       ├── orchestrator.py # Advisory session orchestration
│   │   │       ├── assistant.py    # Conversational assistant service
│   │   │       ├── openai_runtime.py  # OpenAI API client
│   │   │       ├── embeddings.py   # Vector embedding generation
│   │   │       ├── aws.py          # AWS read-only discovery
│   │   │       ├── aws_onboarding.py  # AWS IAM role setup
│   │   │       ├── execution.py    # Deployment execution engine
│   │   │       ├── store.py        # Session store interface
│   │   │       ├── postgres_store.py  # PostgreSQL session store
│   │   │       └── auth.py         # Authentication middleware
│   │   ├── tests/                  # Test suite
│   │   └── pyproject.toml          # Python dependencies
│   └── web/                        # React frontend
│       ├── src/
│       │   ├── App.tsx             # Main application component
│       │   ├── api.ts              # API client
│       │   └── styles.css          # Styles
│       └── package.json            # Node dependencies
├── packages/
│   └── shared/                     # Shared TypeScript contracts
│       └── src/
│           └── contracts.ts        # Type definitions
├── infra/
│   ├── local-compose.yml           # Docker Compose for local infra
│   └── postgres/
│       └── init.sql                # Database schema
├── .env.example                    # Environment variable template
├── .gitignore
├── package.json                    # npm workspace root
└── README.md
```

---

## Troubleshooting

**"ModuleNotFoundError: No module named 'dotenv'"**
Make sure you installed the API package with `pip install -e ./apps/api`. This includes `python-dotenv` as a dependency.

**"ModuleNotFoundError: No module named 'app'"**
You need to run uvicorn with `--app-dir ./apps/api` so it can find the `app` package.

**Frontend shows "Network Error"**
Ensure the backend is running on port 8000 and `VITE_API_BASE_URL` in your `.env` is set to `http://127.0.0.1:8000`.

**PostgreSQL connection refused**
Run `docker compose -f ./infra/local-compose.yml up -d` or set `SESSION_STORE_BACKEND=inmemory` and `KNOWLEDGE_BACKEND=catalog` to skip Postgres.

**AWS "Access Denied" or "Could not assume role"**
Ensure your local AWS profile has `sts:AssumeRole` permission for the target role ARN. The role must have a trust policy allowing your account.

**Terraform commands fail**
The Terraform CLI must be installed and on your `PATH`. Advisory mode (plan generation) works without Terraform -- it only builds the draft files.

---

## License

This project is provided as-is for educational and development purposes.
