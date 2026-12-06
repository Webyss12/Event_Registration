from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import LoginManager
from flask_wtf.csrf import CSRFProtect

csrf = CSRFProtect()
limiter = Limiter(key_func=get_remote_address)
login_manager = LoginManager()
login_manager.login_view = "staff.login"
login_manager.login_message = "Please sign in as staff to continue."
login_manager.login_message_category = "error"
login_manager.session_protection = "strong"
