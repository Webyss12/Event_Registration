import pytest

from app import create_app
from app.database import connect, init_schema, seed_demo_data

STAFF_USER = "staff"
STAFF_PASS = "test-password-123"


@pytest.fixture()
def app(tmp_path):
    db_path = str(tmp_path / "test.db")
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-secret",
        "DATABASE": db_path,
        "WTF_CSRF_ENABLED": False,
        "RATELIMIT_ENABLED": False,
    })
    conn = connect(db_path)
    init_schema(conn)
    seed_demo_data(conn, STAFF_USER, STAFF_PASS)
    conn.close()
    return app


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def db(app):
    conn = connect(app.config["DATABASE"])
    yield conn
    conn.close()


def event_id(db, title_part):
    return db.execute("SELECT id FROM events WHERE title LIKE ?", (f"%{title_part}%",)).fetchone()["id"]


def register(client, eid, name="Ana Cruz", email="ana@example.com", mobile="09171234567"):
    return client.post(f"/events/{eid}/register",
                       data={"full_name": name, "email": email, "mobile": mobile})


def ticket_code_from(resp):
    return resp.headers["Location"].rsplit("/", 1)[-1]


def staff_login(client):
    return client.post("/staff/login", data={"username": STAFF_USER, "password": STAFF_PASS})
