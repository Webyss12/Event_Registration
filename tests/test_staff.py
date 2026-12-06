from app.database import connect
from tests.conftest import STAFF_PASS, event_id, register, staff_login, ticket_code_from


def test_staff_urls_require_login(client):
    for url in ["/staff/", "/staff/check-in", "/staff/attendees"]:
        resp = client.get(url)
        assert resp.status_code == 302 and "/staff/login" in resp.headers["Location"], url
    assert client.post("/staff/check-in", data={"ticket_code": "X"}).status_code == 302
    assert client.post("/staff/logout").status_code == 302


def test_attendee_with_ticket_still_cannot_open_staff_pages(client, db):
    register(client, event_id(db, "Cebu Dev Meetup"))
    assert "/staff/login" in client.get("/staff/attendees").headers["Location"]


def test_login_success_and_logout(client):
    resp = staff_login(client)
    assert resp.status_code == 302
    assert client.get("/staff/check-in").status_code == 200
    client.post("/staff/logout")
    assert client.get("/staff/check-in").status_code == 302


def test_login_rejects_bad_credentials(client):
    assert client.post("/staff/login", data={"username": "staff", "password": "nope"}).status_code == 401
    assert client.post("/staff/login", data={"username": "ghost", "password": STAFF_PASS}).status_code == 401
    assert client.get("/staff/check-in").status_code == 302


def test_passwords_stored_as_hashes(db):
    row = db.execute("SELECT password_hash FROM staff").fetchone()
    assert STAFF_PASS not in row["password_hash"]
    assert row["password_hash"].startswith(("scrypt:", "pbkdf2:"))


def test_open_redirect_blocked_on_login(client):
    resp = client.post("/staff/login", data={"username": "staff", "password": STAFF_PASS,
                                              "next": "https://evil.example.com"})
    assert "evil.example.com" not in resp.headers["Location"]


def _setup(client, db):
    eid = event_id(db, "Cebu Dev Meetup")
    code = ticket_code_from(register(client, eid))
    staff = client.application.test_client()
    staff_login(staff)
    return eid, code, staff


def _scan(staff, eid, code):
    resp = staff.post(f"/staff/check-in?event_id={eid}", data={"ticket_code": code})
    assert resp.status_code == 302
    return staff.get(resp.headers["Location"]).get_data(as_text=True)


def test_valid_check_in_then_already_checked_in_keeps_first_time(client, db):
    eid, code, staff = _setup(client, db)
    html = _scan(staff, eid, code)
    assert "Checked in" in html and "Ana Cruz" in html and "result-ok" in html
    first = db.execute("SELECT checked_in_at FROM check_ins").fetchone()["checked_in_at"]

    html = _scan(staff, eid, f"  {code.lower()}\n")  # scanner whitespace and case
    assert "Already checked in" in html and "result-warn" in html and "Original check-in" in html
    rows = db.execute("SELECT checked_in_at FROM check_ins").fetchall()
    assert len(rows) == 1 and rows[0]["checked_in_at"] == first


def test_check_in_row_cannot_be_updated(db, client):
    import sqlite3
    import pytest
    eid, code, staff = _setup(client, db)
    _scan(staff, eid, code)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE check_ins SET checked_in_at = '2000-01-01T00:00:00Z'")


def test_unknown_code_is_invalid(client, db):
    eid, _, staff = _setup(client, db)
    html = _scan(staff, eid, "NOPE-123456")
    assert "Invalid ticket" in html and "result-bad" in html
    assert db.execute("SELECT COUNT(*) FROM check_ins").fetchone()[0] == 0


def test_ticket_from_other_event_is_invalid(client, db):
    eid, code, staff = _setup(client, db)
    other = event_id(db, "Hardware")
    html = _scan(staff, other, code)
    assert "Invalid ticket" in html
    assert db.execute("SELECT COUNT(*) FROM check_ins").fetchone()[0] == 0


def test_attendee_list_totals_search_and_empty_state(client, db):
    eid = event_id(db, "Cebu Dev Meetup")
    staff = client.application.test_client()
    staff_login(staff)
    assert "No one has registered" in staff.get(f"/staff/attendees?event_id={eid}").get_data(as_text=True)

    c1 = ticket_code_from(register(client, eid, name="Ana Cruz", email="ana@example.com"))
    register(client.application.test_client(), eid, name="Ben Reyes", email="ben@example.com")
    _scan(staff, eid, c1)

    html = staff.get(f"/staff/attendees?event_id={eid}").get_data(as_text=True)
    assert "<strong>2</strong> of <strong>30</strong> capacity" in html
    assert "<strong>1</strong> of <strong>2</strong> registered checked in" in html
    assert "Ana Cruz" in html and "Ben Reyes" in html

    by_name = staff.get(f"/staff/attendees?event_id={eid}&q=ben").get_data(as_text=True)
    assert "Ben Reyes" in by_name and "Ana Cruz" not in by_name
    by_code = staff.get(f"/staff/attendees?event_id={eid}&q={c1}").get_data(as_text=True)
    assert "Ana Cruz" in by_code and "Ben Reyes" not in by_code
    assert "No attendees match" in staff.get(f"/staff/attendees?event_id={eid}&q=zzzz").get_data(as_text=True)
    assert "No attendees match" in staff.get(f"/staff/attendees?event_id={eid}&q=%25").get_data(as_text=True)


def test_csrf_blocks_forged_post(tmp_path):
    from app import create_app
    app = create_app({"TESTING": True, "SECRET_KEY": "k", "DATABASE": str(tmp_path / "c.db"),
                      "RATELIMIT_ENABLED": False})
    resp = app.test_client().post("/staff/login", data={"username": "a", "password": "b"})
    assert resp.status_code == 400
