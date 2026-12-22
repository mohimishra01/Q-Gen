import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ.update(
    DATABASE_URL=f"sqlite:///{_tmp}/test.db",
    SECRET_KEY="test-secret-key-test-secret-key-12",
    ALGORITHM="HS256",
    REDIS_URL="memory://",
    GROQ_API_KEY="dummy",
)