# Ultimate Inference Speed Test — Project Plan

**Repository:** `benwalkerai/ultimate_inference_speed_test`
**Location:** `/inference-benchmark/`
**Status:** Phase 1 — Foundation

---

## Current State Analysis

**Existing Files:**

| File | Size | State |
|------|------|-------|
| `inference-benchmark/database.py` | 578 bytes | Partial (BenchmarkResult model) |
| `inference-benchmark/templates/index.html` | — | Frontend UI with benchmark config |
| `inference-benchmark/static/style.css` | 445 lines | Dark theme styling |
| `inference-benchmark/static/charts.js` | 0 bytes | Empty |
| `inference-benchmark/templates/benchmark.html` | 0 bytes | Empty |
| `inference-benchmark/templates/results.html` | 0 bytes | Empty |
| `inference-benchmark/app.py` | 0 bytes | Empty Flask app |
| `inference-benchmark/models.py` | 0 bytes | Empty models |
| `inference-benchmark/benchmark.py` | 0 bytes | Empty benchmark engine |
| `inference-benchmark/pyproject.toml` | 165 bytes | No dependencies |
| `inference-benchmark/main.py` | 97 bytes | Basic entry point |

**Issues Found:**
- `database.py` has a model but no Flask-SQLAlchemy initialization
- `templates/benchmark.html` and `templates/results.html` are empty
- `static/charts.js` is empty
- `app.py` is empty
- No dependencies in `pyproject.toml`
- Missing API routes, benchmark logic, and result processing

---

## Phase 1: Foundation

### 1.1 Project Setup
- **File:** `/inference-benchmark/pyproject.toml`
- **Steps:**
  1. Add Flask dependency
  2. Add Flask-SQLAlchemy dependency
  3. Add aiohttp for async HTTP requests
  4. Add numpy for statistical calculations
  5. Add gunicorn for production server
- **Dependencies to add:**
  ```toml
  dependencies = [
    "flask>=3.0.0",
    "flask-sqlalchemy>=3.1.1",
    "aiohttp>=3.9.0",
    "numpy>=1.26.0",
    "gunicorn>=21.2.0"
  ]
  ```
- **Acceptance Criteria:** All dependencies added and installable

### 1.2 Database Configuration
- **File:** `/inference-benchmark/database.py`
- **Depends on:** Phase 1.1
- **Steps:**
  1. Create Flask app factory pattern
  2. Initialize SQLAlchemy with app
  3. Create database URI configuration
  4. Add migration setup with Flask-Migrate
  5. Implement `init_db()` function
- **Deliverable:** Fully functional database with BenchmarkResult model
- **Acceptance Criteria:** Database initializes without errors and model can be queried

---

## Phase 2: Core Functionality

### 2.1 Benchmark Engine
- **File:** `/inference-benchmark/benchmark.py`
- **Depends on:** Phase 1.1, 1.2
- **Steps:**
  1. Implement async HTTP client using aiohttp
  2. Create `run_single_benchmark()` function
  3. Implement TTFT (Time To First Token) measurement
  4. Implement latency measurement (P50, P95, P99)
  5. Calculate tokens per second
  6. Implement result aggregation statistics
  7. Add error handling and retry logic
- **Deliverable:** Complete benchmark engine with statistics
- **Acceptance Criteria:** Can benchmark a single endpoint and return metrics

### 2.2 API Routes
- **File:** `/inference-benchmark/app.py`
- **Depends on:** Phase 2.1
- **Steps:**
  1. Create Flask app with Blueprints
  2. Implement `/api/run-benchmark` POST endpoint
  3. Implement `/api/results` GET endpoint
  4. Implement `/api/results/<id>` GET endpoint
  5. Add request validation
  6. Add CORS support
  7. Implement async benchmark execution
- **Deliverable:** Complete REST API
- **Acceptance Criteria:** API endpoints respond correctly with proper error handling

### 2.3 Result Storage
- **File:** `/inference-benchmark/models.py`
- **Depends on:** Phase 1.2
- **Steps:**
  1. Create Endpoint model for storing endpoint configurations
  2. Create Result model for individual benchmark runs
  3. Implement relationship between Endpoint and Result
  4. Add index on created_at for performance
  5. Implement Result summary method
- **Deliverable:** Complete data models with relationships
- **Acceptance Criteria:** Results can be stored and queried by endpoint

---

## Phase 3: Frontend & UI

### 3.1 Results Dashboard
- **File:** `/inference-benchmark/templates/results.html`
- **Depends on:** Phase 2.2
- **Steps:**
  1. Implement result card layout
  2. Add comparison table
  3. Integrate Chart.js (replace broken reference in index.html)
  4. Add download CSV functionality
  5. Add export JSON functionality
  6. Add filtering and sorting
- **Deliverable:** Complete results page
- **Acceptance Criteria:** Results display correctly with charts

### 3.2 Improved Index Page
- **File:** `/inference-benchmark/templates/index.html`
- **Depends on:** Phase 3.1
- **Steps:**
  1. Fix Chart.js import (line 11 has syntax error)
  2. Add endpoint persistence (localStorage)
  3. Add preset endpoint templates
  4. Add batch endpoint import (JSON upload)
  5. Add benchmark history sidebar
  6. Add real-time progress indicator
- **Deliverable:** Enhanced main interface
- **Acceptance Criteria:** Index page works without errors

### 3.3 Charts Utility
- **File:** `/inference-benchmark/static/charts.js`
- **Depends on:** Phase 3.1
- **Steps:**
  1. Create ChartConfiguration() function
  2. Add theme support (dark/light mode toggle)
  3. Add export chart as image
  4. Add tooltip customization
  5. Add responsive chart handling
- **Deliverable:** Reusable chart utilities
- **Acceptance Criteria:** Charts render correctly on all screen sizes

---

## Phase 4: Testing & CI

### 4.1 Unit Tests
- **File:** `/tests/test_benchmark.py`
- **Depends on:** Phase 2.1
- **Steps:**
  1. Test TTFT calculation
  2. Test latency percentile calculations
  3. Test result aggregation
  4. Test error handling
- **Acceptance Criteria:** 80%+ code coverage

### 4.2 Integration Tests
- **File:** `/tests/test_api.py`
- **Depends on:** Phase 2.2
- **Steps:**
  1. Test `/api/run-benchmark` endpoint
  2. Test `/api/results` endpoint
  3. Test database persistence
  4. Test concurrent requests
- **Acceptance Criteria:** All API endpoints tested

### 4.3 CI Pipeline
- **File:** `.github/workflows/ci.yml`
- **Depends on:** Phase 4.1, 4.2
- **Steps:**
  1. Setup Python 3.12
  2. Install dependencies with uv
  3. Run linter (ruff)
  4. Run type checker (mypy)
  5. Run tests
  6. Upload coverage report
- **Acceptance Criteria:** CI pipeline runs on push and PR

### 4.4 Type Checking
- **File:** `/inference-benchmark/*.py`
- **Depends on:** Phase 2
- **Steps:**
  1. Add type hints to all functions
  2. Install mypy
  3. Configure mypy.ini
  4. Fix type errors
- **Acceptance Criteria:** No mypy errors

---

## Phase 5: Polish & Documentation

### 5.1 Command-Line Interface
- **File:** `/inference-benchmark/cli.py` (new file)
- **Depends on:** Phase 2
- **Steps:**
  1. Create CLI with click or argparse
  2. Add `run` command
  3. Add `list-results` command
  4. Add `export` command
  5. Add configuration file support
- **Deliverable:** Full CLI tool
- **Acceptance Criteria:** CLI can run benchmarks without web interface

### 5.2 Documentation
- **File:** `/inference-benchmark/README.md`
- **Depends on:** All phases
- **Steps:**
  1. Project overview
  2. Installation instructions
  3. Configuration guide
  4. API documentation
  5. Benchmark methodology explanation
  6. Examples and tutorials
  7. Troubleshooting guide
- **Deliverable:** Comprehensive documentation
- **Acceptance Criteria:** New user can setup and run benchmarks from docs

### 5.3 Performance Optimization
- **File:** `/inference-benchmark/benchmark.py`, `/inference-benchmark/app.py`
- **Depends on:** Phase 2, 4
- **Steps:**
  1. Profile benchmark execution
  2. Optimize database queries
  3. Add caching for repeated requests
  4. Implement pagination for results
  5. Optimize static assets (minify CSS/JS)
- **Deliverable:** Optimized application
- **Acceptance Criteria:** 50% reduction in query time

### 5.4 Security Hardening
- **File:** `/inference-benchmark/app.py`
- **Depends on:** Phase 3
- **Steps:**
  1. Add rate limiting
  2. Implement CSRF protection
  3. Add input sanitization
  4. Secure headers configuration
  5. Add health check endpoint
- **Deliverable:** Secured application
- **Acceptance Criteria:** Security scan passes with no high-risk issues

---

## Dependency Matrix

```
Phase 1.1 (Project Setup)
    ↓
Phase 1.2 (Database) [depends on 1.1]
    ↓
Phase 2.1 (Benchmark Engine) [depends on 1.2]
    ↓
Phase 2.2 (API Routes) [depends on 2.1]
    ↓
Phase 2.3 (Result Storage) [depends on 1.2]
    ↓
Phase 3.1 (Results Dashboard) [depends on 2.2]
    ↓
Phase 3.2 (Improved Index) [depends on 3.1]
    ↓
Phase 3.3 (Charts Utility) [depends on 3.1]
    ↓
Phase 4.1 (Unit Tests) [depends on 2.1]
    ↓
Phase 4.2 (Integration Tests) [depends on 2.2]
    ↓
Phase 4.3 (CI Pipeline) [depends on 4.1, 4.2]
    ↓
Phase 4.4 (Type Checking) [depends on 2]
    ↓
Phase 5.1 (CLI) [depends on 2]
    ↓
Phase 5.2 (Documentation) [depends on ALL]
    ↓
Phase 5.3 (Performance) [depends on 2, 4]
    ↓
Phase 5.4 (Security) [depends on 3]
```

---

## Milestones

| Milestone | Phase | Target | Status |
|-----------|-------|--------|--------|
| Milestone 1 | Phase 1 | Week 2 | In Progress |
| Milestone 2 | Phase 2 | Week 4 | Pending |
| Milestone 3 | Phase 3 | Week 6 | Pending |
| Milestone 4 | Phase 4 | Week 8 | Pending |
| Milestone 5 | Phase 5 | Week 10 | Pending |

**Total Estimated Duration:** 10 weeks for production-ready release

---

## Next Immediate Action

Begin Phase 1.1: Update `pyproject.toml` with dependencies (flask, flask-sqlalchemy, aiohttp, numpy, gunicorn).