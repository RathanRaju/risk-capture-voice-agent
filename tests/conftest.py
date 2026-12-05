import os
import tempfile

# Keep tests away from your real data/risk_register.db and real API keys.
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "import-time.db")
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key")
os.environ.setdefault("OPENAI_API_KEY", "test-key")
