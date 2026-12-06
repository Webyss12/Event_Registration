import threading

from app.database import connect
from app.models import register as db_register
from tests.conftest import event_id, register, ticket_code_from


def test_events_list_shows_details_and_spots(client, db):
    html = client.get("/").get_data(as_text=True)
    assert "Cebu Dev Meetup 2026" in html
    assert "30 spots left" in html
    assert "Cebu time" in html


def test_seed_has_two_upcoming_events_and_capacity_30(db):
    row = db.execute("SELECT capacity FROM events WHERE title = 'Cebu Dev Meetup 2026'").fetchone()
    assert row["capacity"] == 30
    assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] >= 2


def test_past_event_marked_ended_and_registration_blocked(client, db):
    eid = event_id(db, "Intro to Flask")
    assert "Ended" in client.get("/").get_data(as_text=True)
    detail = client.get(f"/events/{eid}").get_data(as_text=True)
    assert "disabled" in detail
    resp = register(client, eid)
    assert resp.status_code == 302 and "/register" not in resp.headers["Location"]
    assert db.execute("SELECT COUNT(*) FROM registrations").fetchone()[0] == 0


def test_valid_registration_saves_and_issues_unique_code(client, db):
    eid = event_id(db, "Cebu Dev Meetup")
    r1 = register(client, eid)
    assert r1.status_code == 302
    code1 = ticket_code_from(r1)
    assert code1.startswith("CDM-") and len(code1) == 10
    code2 = ticket_code_from(register(client, eid, email="ben@example.com"))
    assert code1 != code2


def test_availability_recalculated_from_database(client, db):
    eid = event_id(db, "Cebu Dev Meetup")
    register(client, eid)
    assert "29 spots left" in client.get("/").get_data(as_text=True)


def test_field_errors_shown_beside_each_field(client, db):
    eid = event_id(db, "Cebu Dev Meetup")
    resp = register(client, eid, name="", email="not-an-email", mobile="12345")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 422
    assert 'id="err-full_name"' in html and 'id="err-email"' in html and 'id="err-mobile"' in html


def test_mobile_format_rules(client, db):
    eid = event_id(db, "Cebu Dev Meetup")
    for bad in ["0917123456", "091712345678", "63917123456", "0817123456 7", "09abc123456"]:
        assert register(client, eid, mobile=bad).status_code == 422, bad
    assert register(client, eid, mobile="0917 123 4567").status_code == 302


def test_duplicate_email_same_event_blocked_case_insensitive(client, db):
    eid = event_id(db, "Cebu Dev Meetup")
    register(client, eid)
    resp = register(client, eid, email="ANA@Example.com")
    assert resp.status_code == 409
    assert "already registered" in resp.get_data(as_text=True)
    assert db.execute("SELECT COUNT(*) FROM registrations").fetchone()[0] == 1


def test_same_email_allowed_for_different_event(client, db):
    a, b = event_id(db, "Cebu Dev Meetup"), event_id(db, "Hardware")
    assert register(client, a).status_code == 302
    assert register(client, b).status_code == 302


def test_database_enforces_duplicate_and_capacity(db):
    import sqlite3
    import pytest
    eid = event_id(db, "Cebu Dev Meetup")
    db.execute("INSERT INTO registrations (event_id, full_name, email, mobile, ticket_code, registered_at) "
               "VALUES (?, 'A', 'a@x.com', '09170000000', 'T-1', '2026-01-01T00:00:00Z')", (eid,))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO registrations (event_id, full_name, email, mobile, ticket_code, registered_at) "
                   "VALUES (?, 'B', 'a@x.com', '09170000001', 'T-2', '2026-01-01T00:00:00Z')", (eid,))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO registrations (event_id, full_name, email, mobile, ticket_code, registered_at) "
                   "VALUES (?, 'C', 'c@x.com', '09170000002', 'T-1', '2026-01-01T00:00:00Z')", (eid,))
    db.execute("UPDATE events SET capacity = 1 WHERE id = ?", (eid,))
    with pytest.raises(sqlite3.IntegrityError, match="event_full"):
        db.execute("INSERT INTO registrations (event_id, full_name, email, mobile, ticket_code, registered_at) "
                   "VALUES (?, 'D', 'd@x.com', '09170000003', 'T-3', '2026-01-01T00:00:00Z')", (eid,))


def test_foreign_keys_enforced(db):
    import sqlite3
    import pytest
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO registrations (event_id, full_name, email, mobile, ticket_code, registered_at) "
                   "VALUES (9999, 'A', 'a@x.com', '09170000000', 'T-9', '2026-01-01T00:00:00Z')")


def test_full_event_blocks_page_and_server(client, db):
    eid = event_id(db, "Cebu Dev Meetup")
    db.execute("UPDATE events SET capacity = 1 WHERE id = ?", (eid,))
    assert register(client, eid).status_code == 302
    detail = client.get(f"/events/{eid}").get_data(as_text=True)
    assert "Full" in detail and "disabled" in detail
    other = client.application.test_client()
    resp = register(other, eid, email="late@example.com")
    assert resp.status_code == 302 and "/register" not in resp.headers["Location"]
    assert db.execute("SELECT COUNT(*) FROM registrations").fetchone()[0] == 1


def test_concurrent_registrations_never_exceed_capacity(app, db):
    eid = event_id(db, "Cebu Dev Meetup")
    db.execute("UPDATE events SET capacity = 3 WHERE id = ?", (eid,))
    results = []

    def worker(n):
        conn = connect(app.config["DATABASE"])
        results.append(db_register(conn, eid, f"P{n}", f"p{n}@example.com", "09171234567").status)
        conn.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count("ok") == 3
    assert results.count("full") == 9
    assert db.execute("SELECT COUNT(*) FROM registrations").fetchone()[0] == 3


def test_ticket_page_after_registration(client, db):
    eid = event_id(db, "Cebu Dev Meetup")
    code = ticket_code_from(register(client, eid))
    html = client.get(f"/ticket/{code}").get_data(as_text=True)
    assert "Ana Cruz" in html and code in html and "data:image/png;base64," in html
    assert "6:00 PM to 9:00 PM" in html and "Cebu IT Park" in html


def test_ticket_page_hidden_from_other_browsers(client, db, app):
    eid = event_id(db, "Cebu Dev Meetup")
    code = ticket_code_from(register(client, eid))
    stranger = app.test_client()
    resp = stranger.get(f"/ticket/{code}")
    assert resp.status_code == 302 and "/find-ticket" in resp.headers["Location"]
    assert "Ana Cruz" not in stranger.get(f"/ticket/{code}", follow_redirects=True).get_data(as_text=True)


def test_ticket_retrieval_by_email_and_mobile(client, app, db):
    eid = event_id(db, "Cebu Dev Meetup")
    code = ticket_code_from(register(client, eid))
    for contact in ["ana@example.com", "ANA@example.com", "09171234567"]:
        stranger = app.test_client()
        resp = stranger.post("/find-ticket", data={"ticket_code": code.lower(), "contact": contact})
        assert resp.status_code == 302, contact
        assert "Ana Cruz" in stranger.get(resp.headers["Location"]).get_data(as_text=True)


def test_ticket_retrieval_wrong_details_reveals_nothing(client, app, db):
    eid = event_id(db, "Cebu Dev Meetup")
    code = ticket_code_from(register(client, eid))
    stranger = app.test_client()
    for data in [{"ticket_code": code, "contact": "wrong@example.com"},
                 {"ticket_code": "ZZZ-AAAAAA", "contact": "ana@example.com"},
                 {"ticket_code": code, "contact": ""}]:
        resp = stranger.post("/find-ticket", data=data)
        html = resp.get_data(as_text=True)
        assert resp.status_code == 404
        assert "Ticket not found" in html
        assert "Ana Cruz" not in html and "Cebu Dev Meetup" not in html.split("<main")[1]


def test_qr_encodes_ticket_code():
    import base64
    import io

    from PIL import Image

    from app.qr import ticket_qr_data_uri
    cv2 = __import__("pytest").importorskip("cv2")
    import numpy as np
    uri = ticket_qr_data_uri("CDM-7K3P9Q")
    img = Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1]))).convert("L")
    text, _, _ = cv2.QRCodeDetector().detectAndDecode(np.array(img))
    assert text == "CDM-7K3P9Q"


def test_security_headers_present(client):
    resp = client.get("/")
    assert "default-src 'self'" in resp.headers["Content-Security-Policy"]
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["X-Content-Type-Options"] == "nosniff"


def test_html_in_name_is_escaped(client, db, app):
    eid = event_id(db, "Cebu Dev Meetup")
    resp = register(client, eid, name="<script>alert(1)</script>")
    html = client.get(resp.headers["Location"]).get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_sql_injection_attempt_in_lookup_is_harmless(client):
    resp = client.post("/find-ticket", data={"ticket_code": "' OR 1=1 --", "contact": "' OR '1'='1"})
    assert resp.status_code == 404
