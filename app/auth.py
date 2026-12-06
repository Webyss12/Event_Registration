from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from . import models
from .database import get_db
from .extensions import login_manager

# Verified against when the username does not exist, so response time
# does not reveal which usernames are real.
_DUMMY_HASH = generate_password_hash("not-a-real-password")


class StaffUser(UserMixin):
    def __init__(self, row):
        self.id = str(row["id"])
        self.username = row["username"]


@login_manager.user_loader
def load_user(user_id: str):
    try:
        row = models.get_staff(get_db(), int(user_id))
    except ValueError:
        return None
    return StaffUser(row) if row else None


def authenticate(username: str, password: str):
    row = models.get_staff_by_username(get_db(), (username or "").strip())
    if row is None:
        check_password_hash(_DUMMY_HASH, password or "")
        return None
    if not check_password_hash(row["password_hash"], password or ""):
        return None
    return StaffUser(row)
