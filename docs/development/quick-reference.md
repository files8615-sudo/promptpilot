# Quick Reference Guide - Prompt Intelligence System

## 🚀 Quickstart (Copy-Paste Commands)

### 1. Backend Setup (5 minutes)
```bash
# Create and activate virtual environment
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Copy environment template
cp .env.example .env
# Edit .env with your OpenAI API key (optional for basic testing)

# Run backend
python api.py
```

**Result**: Backend running at `http://localhost:8000`

### 2. Frontend Setup (5 minutes)
```bash
# In a new terminal
cd frontend
npm install
npm run dev
```

**Result**: Frontend running at `http://localhost:5173`

### 3. Test Everything
```bash
# In project root
python -m pytest tests/test_api.py::TestRootAPI::test_root_endpoint -v
```

---

## 📡 API Quick Commands

### Test Health Endpoint
```bash
curl http://localhost:8000/health
# Returns: {"status":"ok","service":"Prompt Intelligence System API",...}
```

### Analyze a Prompt
```bash
curl -X POST http://localhost:8000/analyze-prompt \
  -H "Content-Type: application/json" \
  -d '{
    "raw_prompt": "build a website",
    "audience": "small business owners",
    "enable_optimization": false
  }'
```

### Read API Documentation
```
Browser: http://localhost:8000/docs
Alternative: http://localhost:8000/redoc
```

---

## 🧪 Testing Quick Commands

### Run All Tests
```bash
python -m pytest tests/ -v
```

### Run Specific Test File
```bash
python -m pytest tests/test_api.py -v          # Integration tests
python -m pytest tests/test_unit.py -v         # Unit tests
python -m pytest tests/test_simple.py -v       # Simple test
```

### Run Single Test
```bash
python -m pytest tests/test_api.py::TestRootAPI::test_root_endpoint -v
```

### Test with Output
```bash
python -m pytest tests/ -v -s
```

### Test Coverage
```bash
python -m pytest tests/ --cov --cov-report=html
```

---

## 📁 Important Files

| File | Purpose | Key Info |
|------|---------|----------|
| `api.py` | FastAPI server | Main entry point, start with `python api.py` |
| `main.py` | Prompt analysis core | Heuristic analyzer, composer, agent |
| `database/models.py` | Database models | User, PromptAnalysis, UserFeedback |
| `database/service.py` | Database operations | User CRUD, analysis tracking |
| `auth.py` | Authentication | JWT tokens, password hashing |
| `error_handling.py` | Error system | Custom exceptions, handlers |
| `logging_config.py` | Logging setup | Structured logging, file + console |
| `llm_service.py` | LLM integration | OpenAI, Claude, Replicate support |
| `tests/conftest.py` | Test config | Pytest fixtures |
| `tests/test_api.py` | API tests | 8+ integration tests |
| `tests/test_unit.py` | Unit tests | 8 core logic tests |

---

## 🔑 Environment Variables

### Minimal Setup (Required)
```bash
DATABASE_URL=sqlite:///./test.db
JWT_SECRET_KEY=your-secret-key-here-at-least-32-characters
```

### With LLM Support
```bash
OPENAI_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...
```

### Full Configuration
See `.env.example` file

---

## 💡 Common Tasks

### Register a User
```python
import requests
response = requests.post('http://localhost:8000/auth/register', json={
    'username': 'testuser',
    'email': 'test@example.com',
    'password': 'password123'
})
print(response.json())
```

### Login and Get Token
```python
import requests
response = requests.post('http://localhost:8000/auth/login', json={
    'username': 'testuser',
    'password': 'password123'
})
token = response.json()['access_token']
print(f"Token: {token}")
```

### Use Token in Requests
```python
headers = {'Authorization': f'Bearer {token}'}
response = requests.get('http://localhost:8000/user/analyses', headers=headers)
print(response.json())
```

### Analyze Prompt with Optimization
```python
import requests
token = "YOUR_JWT_TOKEN"
response = requests.post(
    'http://localhost:8000/analyze-prompt',
    json={
        'raw_prompt': 'Create a business plan',
        'audience': 'startup founders',
        'context_notes': ['B2B SaaS', 'AI focus'],
        'constraints': ['Limited budget'],
        'enable_optimization': True
    },
    headers={'Authorization': f'Bearer {token}'}
)
print(response.json())
```

---

## 🐛 Troubleshooting

### Issue: "ModuleNotFoundError"
```bash
# Solution: Install missing package
pip install -r requirements.txt
```

### Issue: Database Connection Error
```bash
# Check PostgreSQL running (if using PostgreSQL)
psql -U postgres -c "SELECT 1"

# Or use SQLite (change DATABASE_URL in .env)
DATABASE_URL=sqlite:///./test.db
```

### Issue: JWT Token Invalid
```bash
# Token might have expired
# Register/login again to get new token
# Or use refresh endpoint (if implemented)
```

### Issue: Port 8000 Already in Use
```bash
# Use different port
uvicorn api:app --port 8000

# Or kill process using port 8000
# Windows: netstat -ano | findstr :8000
# Linux: lsof -i :8000 | kill -9 <PID>
```

### Issue: Frontend Can't Connect to Backend
```bash
# Check CORS_ORIGINS in .env includes frontend URL
CORS_ORIGINS=http://localhost:5173
```

---

## 📊 System Architecture (Simple)

```
User Browser
    ↓ HTTP/WebSocket
FastAPI Backend (8000)
    ├─ REST API
    ├─ WebSocket (analytics)
    └─ Authentication
         ↓ SQL
   Database
    ├─ Users
    ├─ Analyses
    └─ Feedback
         ↓ API Calls
   LLM Services
    ├─ OpenAI
    ├─ Claude
    └─ Others
```

---

## 📦 Key Endpoints

```
POST   /auth/register              - Register user
POST   /auth/login                 - Login (returns token)

POST   /analyze-prompt             - Analyze prompt
GET    /user/analyses              - User's analyses
POST   /feedback                   - Submit feedback

GET    /analytics                  - System analytics
GET    /user/analytics             - User analytics
WS     /ws/analytics               - Real-time updates

GET    /health                     - System status
GET    /                          - API info
```

---

## 🗂️ Project Structure

```
Agent_Promte/
├── api.py                    # Main FastAPI app
├── main.py                   # Analysis engine
├── auth.py                   # Authentication
├── llm_service.py            # LLM integration
├── error_handling.py         # Exceptions
├── logging_config.py         # Logging setup
├── database/
│   ├── models.py            # ORM models
│   └── service.py           # Database ops
├── tests/
│   ├── conftest.py          # Test config
│   ├── test_api.py          # API tests
│   └── test_unit.py         # Unit tests
├── frontend/                 # React app
├── logs/                     # Log files
├── requirements.txt          # Dependencies
└── *.md                      # Documentation
```

---

## ✨ Features at Glance

### Core
- ✅ Prompt analysis & optimization
- ✅ Task type inference
- ✅ Clarity & completeness checking
- ✅ Multiple variant generation

### Security
- ✅ JWT authentication
- ✅ BCrypt password hashing
- ✅ Input validation
- ✅ Error handling

### Scalability
- ✅ RESTful API design
- ✅ WebSocket support
- ✅ Database ORM (SQLAlchemy)
- ✅ Structured logging

### Developer Experience
- ✅ Type hints (Pydantic)
- ✅ API documentation (Swagger)
- ✅ Comprehensive tests
- ✅ Clear error messages

---

## 📚 Documentation Files

| File | Content |
|------|---------|
| `PROJECT_README.md` | Main overview & getting started |
| `IMPLEMENTATION_GUIDE.md` | Technical details & architecture |
| `TEST_REPORT.md` | Test strategy & coverage |
| `DEPLOYMENT_CHECKLIST.md` | Production deployment guide |
| `FINAL_SUMMARY.md` | Project completion summary |
| `QUICK_REFERENCE.md` | This file - quick commands |

---

## 🎯 Next Steps

### For Development
1. Read `PROJECT_README.md`
2. Follow "Quick Start" above
3. Run tests to verify setup
4. Check `IMPLEMENTATION_GUIDE.md` for details

### For Deployment
1. Follow `DEPLOYMENT_CHECKLIST.md`
2. Configure PostgreSQL database
3. Set environment variables
4. Use Docker or cloud platform
5. Monitor with logging system

### For Integration
1. Check API docs at `http://localhost:8000/docs`
2. See example workflows in `PROJECT_README.md`
3. Use provided Python/curl examples

---

## 🚀 Performance Tips

### Development
- Use SQLite for quick testing
- Enable auto-reload: `python api.py`
- Check logs in `logs/app.log`

### Production
- Use PostgreSQL instead of SQLite
- Enable connection pooling
- Add Redis caching
- Use Gunicorn with multiple workers
- Monitor with APM tools

---

## 🔐 Security Checklist

- [ ] Change `JWT_SECRET_KEY` to random string
- [ ] Set strong database password
- [ ] Configure CORS to specific domains
- [ ] Use HTTPS in production
- [ ] Enable rate limiting
- [ ] Keep dependencies updated
- [ ] Review error logs regularly

---

## 📞 Getting Help

### Documentation
1. Check relevant `.md` file
2. Read code comments
3. Check test examples

### Testing
```bash
python -m pytest tests/ -v -s
```

### Debugging
```bash
# Check logs
tail -f logs/app.log
tail -f logs/error.log

# Test endpoint
curl http://localhost:8000/health

# Check imports
python -c "from api import app; print('OK')"
```

---

## ⚡ Pro Tips

1. **Export bash aliases** (optional)
   ```bash
   alias pytest-watch="pytest tests/ --tb=short -v"
   alias run-backend="python api.py"
   alias run-tests="python -m pytest tests/ -v"
   ```

2. **Use VS Code debugger** for debugging
   - Set breakpoints in VS Code
   - Run with `python -m pdb api.py`

3. **Monitor in real-time**
   ```bash
   # Terminal 1
   python api.py
   
   # Terminal 2
   tail -f logs/app.log
   ```

4. **Test API with Postman/Insomnia**
   - Import API from `http://localhost:8000/openapi.json`
   - Save requests for reuse

---

## 🎓 Learning Path

1. **Day 1**: Setup & run tests
2. **Day 2**: Read implementation guide
3. **Day 3**: Review API endpoints
4. **Day 4**: Deploy locally with fresh database
5. **Day 5**: Deploy to staging environment

---

**Version**: 2.1.0  
**Status**: Production Ready ✅  
**Last Updated**: 2024