# Ultimate Inference Speed Test - Project Plan

## Current State Summary

The repository has evolved significantly from the initial state. Key developments:

### Completed (Phase 1)
- **Project Setup**: Dependencies configured in `pyproject.toml`
  - Flask, Flask-SQLAlchemy, aiohttp, numpy, gunicorn
  - Development tools: pytest, ruff, mypy, Flask-CORS, Flask-Limiter, Flask-WTF, Flask-Talisman, Click
- **Database**: Complete SQLAlchemy implementation
  - `database.py` with `BenchmarkResult` model
  - Flask application factory pattern
  - Migration setup ready
- **Data Models**: `models.py` prepared for Endpoint and Result relationships

### In Progress (Phase 2)
- **Benchmark Engine**: Core functionality being implemented in `benchmark.py`
- **API Routes**: Flask routes in `app.py`
- **CLI Tool**: Entry point configured in `main.py` and `pyproject.toml`

### Testing & CI (Phase 4)
- **Test Structure**: `tests/` directory with unit and integration tests
- **CI Pipeline**: GitHub Actions workflow defined
- **Tooling**: Ruff, MyPy, Pytest configured

---

## Detailed Implementation Plan

### Phase 1: Foundation

#### 1.1 Project Setup ✅ COMPLETED
- **File**: `/inference-benchmark/pyproject.toml`
- **Status**: ✅ All dependencies added
- **Deliverables**:
  ```toml
  dependencies = [
      "flask>=3.0.0",
      "flask-sqlalchemy>=3.1.1",
      "aiohttp>=3.9.0",
      "numpy>=1.26.0",
      "gunicorn>=21.2.0",
      "flask-limiter>=4.1.1",
      "flask-wtf>=1.3.0",
      "flask-talisman>=1.1.0",
      "click>=8.0.0",
  ]
  dev = [
      "pytest>=8.0.0",
      "pytest-asyncio>=0.24.0",
      "pytest-cov>=4.0.0",
      "ruff>=0.8.0",
      "mypy>=1.11.0",
      "flask-cors>=4.0.0",
  ]
  ```
- **Acceptance Criteria**: ✅ Dependencies installable via `uv sync`

#### 1.2 Database Configuration ✅ COMPLETED
- **File**: `/inference-benchmark/database.py`
- **Dependencies**: Phase 1.1
- **Status**: ✅ Complete implementation
- **Deliverables**:
  ```python
  - Flask app factory pattern (create_app())
  - SQLAlchemy initialized (db = SQLAlchemy())
  - BenchmarkResult model with all required fields
  - to_dict() method for serialization
  - init_db() function for database initialization
  ```
- **Acceptance Criteria**: ✅ Database initializes without errors and model can be queried

---

### Phase 2: Core Functionality

#### 2.1 Benchmark Engine 🔄 IN PROGRESS
- **File**: `/inference-benchmark/benchmark.py`
- **Dependencies**: Phase 1.1, Phase 1.2
- **Required Components**:
  1. Async HTTP client using aiohttp
  2. `run_single_benchmark()` function
  3. TTFT (Time To First Token) measurement
  4. Latency measurement (P50, P95, P99)
  5. Tokens per second calculation
  6. Result aggregation statistics
  7. Error handling and retry logic
- **Acceptance Criteria**: Can benchmark a single endpoint and return metrics

#### 2.2 API Routes 🔄 IN PROGRESS
- **File**: `/inference-benchmark/app.py`
- **Dependencies**: Phase 2.1
- **Required Endpoints**:
  ```python
  - POST /api/run-benchmark - Execute benchmark
  - GET /api/results - List all results
  - GET /api/results/<id> - Get specific result
  - POST /api/endpoints - Add new endpoint
  - GET /api/endpoints - List all endpoints
  ```
- **Features**:
  - Request validation
  - CORS support
  - Async benchmark execution
  - Rate limiting (Flask-Limiter)
  - CSRF protection (Flask-WTF)
- **Acceptance Criteria**: API endpoints respond correctly with proper error handling

#### 2.3 Result Storage 🔄 IN PROGRESS
- **File**: `/inference-benchmark/models.py`
- **Dependencies**: Phase 1.2
- **Required Models**:
  ```python
  - Endpoint: Store endpoint configurations
  - Result: Individual benchmark runs
  - Relationship between Endpoint and Result
  - Index on created_at for performance
  - Result summary method
  ```
- **Acceptance Criteria**: Results can be stored and queried by endpoint

---

### Phase 3: Frontend & UI

#### 3.1 Results Dashboard 🔄 IN PROGRESS
- **File**: `/inference-benchmark/templates/results.html`
- **Dependencies**: Phase 2.2
- **Required Features**:
  1. Result card layout
  2. Comparison table
  3. Chart.js integration (proper import)
  4. Download CSV functionality
  5. Export JSON functionality
  6. Filtering and sorting
- **Acceptance Criteria**: Results display correctly with charts

#### 3.2 Improved Index Page 🔄 IN PROGRESS
- **File**: `/inference-benchmark/templates/index.html`
- **Dependencies**: Phase 3.1
- **Required Features**:
  1. Fix Chart.js import (syntax error in existing code)
  2. Endpoint persistence (localStorage)
  3. Preset endpoint templates
  4. Batch endpoint import (JSON upload)
  5. Benchmark history sidebar
  6. Real-time progress indicator
- **Acceptance Criteria**: Index page works without errors

#### 3.3 Charts Utility 🔄 IN PROGRESS
- **File**: `/inference-benchmark/static/charts.js`
- **Dependencies**: Phase 3.1
- **Required Features**:
  1. Chart configuration utility
  2. Dark/light theme support
  3. Export chart as image
  4. Custom tooltip
  5. Responsive chart handling
- **Acceptance Criteria**: Charts render correctly on all screen sizes

---

### Phase 4: Testing & CI

#### 4.1 Unit Tests 🔄 IN PROGRESS
- **File**: `/inference-benchmark/tests/test_benchmark.py`
- **Dependencies**: Phase 2.1
- **Required Tests**:
  1. TTFT calculation tests
  2. Latency percentile calculations
  3. Result aggregation tests
  4. Error handling tests
- **Acceptance Criteria**: 80%+ code coverage

#### 4.2 Integration Tests 🔄 IN PROGRESS
- **File**: `/inference-benchmark/tests/test_api.py`
- **Dependencies**: Phase 2.2
- **Required Tests**:
  1. `/api/run-benchmark` endpoint tests
  2. `/api/results` endpoint tests
  3. Database persistence tests
  4. Concurrent request tests
- **Acceptance Criteria**: All API endpoints tested

#### 4.3 CI Pipeline 🔄 IN PROGRESS
- **File**: `.github/workflows/ci.yml`
- **Dependencies**: Phase 4.1, Phase 4.2
- **Required Steps**:
  1. Setup Python 3.12
  2. Install dependencies with uv
  3. Run linter (ruff)
  4. Run type checker (mypy)
  5. Run tests
  6. Upload coverage report
- **Acceptance Criteria**: CI pipeline runs on push and PR

#### 4.4 Type Checking 🔄 IN PROGRESS
- **File**: `/inference-benchmark/*.py`
- **Dependencies**: Phase 2
- **Required Steps**:
  1. Add type hints to all functions
  2. Install mypy
  3. Configure mypy.ini
  4. Fix type errors
- **Configuration**: Already in `pyproject.toml`
- **Acceptance Criteria**: No mypy errors

---

### Phase 5: Polish & Documentation

#### 5.1 Command-Line Interface 🔄 IN PROGRESS
- **File**: `/inference-benchmark/cli.py`
- **Dependencies**: Phase 2
- **Required Features**:
  ```python
  - CLI with click or argparse
  - run command
  - list-results command
  - export command
  - Configuration file support
  ```
- **Configuration**: Entry point defined in `pyproject.toml`
- **Acceptance Criteria**: CLI can run benchmarks without web interface

#### 5.2 Documentation 🔄 IN PROGRESS
- **File**: `/inference-benchmark/README.md`
- **Dependencies**: All phases
- **Required Sections**:
  1. Project overview
  2. Installation instructions
  3. Configuration guide
  4. API documentation
  5. Benchmark methodology explanation
  6. Examples and tutorials
  7. Troubleshooting guide
- **Acceptance Criteria**: New user can setup and run benchmarks from docs

#### 5.3 Performance Optimization 🔄 IN PROGRESS
- **Files**: `/inference-benchmark/benchmark.py`, `/inference-benchmark/app.py`
- **Dependencies**: Phase 2, Phase 4
- **Optimization Tasks**:
  1. Profile benchmark execution
  2. Optimize database queries
  3. Add caching for repeated requests
  4. Implement pagination for results
  5. Optimize static assets (minify CSS/JS)
- **Acceptance Criteria**: 50% reduction in query time

#### 5.4 Security Hardening 🔄 IN PROGRESS
- **File**: `/inference-benchmark/app.py`
- **Dependencies**: Phase 3
- **Security Tasks**:
  1. Rate limiting (Flask-Limiter)
  2. CSRF protection (Flask-WTF)
  3. Input sanitization
  4. Secure headers (Flask-Talisman)
  5. Health check endpoint
- **Acceptance Criteria**: Security scan passes with no high-risk issues

---

## Dependency Matrix

```
Phase 1.1 (Project Setup) ✅
    ↓
Phase 1.2 (Database) ✅ [depends on 1.1]
    ↓
Phase 2.1 (Benchmark Engine) 🔄 [depends on 1.2]
    ↓
Phase 2.2 (API Routes) 🔄 [depends on 2.1]
    ↓
Phase 2.3 (Result Storage) 🔄 [depends on 1.2]
    ↓
Phase 3.1 (Results Dashboard) 🔄 [depends on 2.2]
    ↓
Phase 3.2 (Improved Index) 🔄 [depends on 3.1]
    ↓
Phase 3.3 (Charts Utility) 🔄 [depends on 3.1]
    ↓
Phase 4.1 (Unit Tests) 🔄 [depends on 2.1]
    ↓
Phase 4.2 (Integration Tests) 🔄 [depends on 2.2]
    ↓
Phase 4.3 (CI Pipeline) 🔄 [depends on 4.1, 4.2]
    ↓
Phase 4.4 (Type Checking) 🔄 [depends on 2]
    ↓
Phase 5.1 (CLI) 🔄 [depends on 2]
    ↓
Phase 5.2 (Documentation) 🔄 [depends on ALL]
    ↓
Phase 5.3 (Performance) 🔄 [depends on 2, 4]
    ↓
Phase 5.4 (Security) 🔄 [depends on 3]
```

---

## Milestones

- **Milestone 1 (Week 2)**: Phase 1 complete ✅ Database working, dependencies installed
- **Milestone 2 (Week 4)**: Phase 2 complete 🔄 Benchmark engine and API functional
- **Milestone 3 (Week 6)**: Phase 3 complete 🔄 UI complete and tested
- **Milestone 4 (Week 8)**: Phase 4 complete 🔄 Tests passing, CI working
- **Milestone 5 (Week 10)**: Phase 5 complete 🔄 Production-ready, documented

**Total Estimated Duration**: 10 weeks for production-ready release

---

## Files Structure

```
inference-benchmark/
├── app.py                    # Flask application (routes)
├── benchmark.py              # Benchmark engine
├── cli.py                    # Command-line interface
├── database.py               # Database models (✅ complete)
├── main.py                   # Application entry point
├── models.py                 # Data models
├── pyproject.toml            # Project configuration (✅ complete)
├── static/
│   ├── style.css             # Stylesheet (✅ complete)
│   └── charts.js             # Chart utilities
├── templates/
│   ├── index.html            # Main page
│   ├── benchmark.html        # Benchmark page
│   └── results.html          # Results page
└── tests/
    ├── conftest.py           # Test fixtures
    ├── test_api.py           # API integration tests
    ├── test_benchmark.py     # Benchmark unit tests
    └── test_database.py      # Database tests
```

---

## Next Steps (Immediate Actions)

1. **Complete Phase 2**:
   - Implement benchmark engine (`benchmark.py`)
   - Complete API routes (`app.py`)
   - Implement result storage (`models.py`)

2. **Complete Phase 3**:
   - Fix `index.html` Chart.js import
   - Implement `results.html` dashboard
   - Create `charts.js` utilities

3. **Complete Phase 4**:
   - Implement test fixtures (`conftest.py`)
   - Write unit tests (`test_benchmark.py`)
   - Write integration tests (`test_api.py`)

4. **Documentation**:
   - Update `README.md` with comprehensive documentation
   - Add API documentation

---

*This project plan was generated on Fri Nov 13, 2026*
