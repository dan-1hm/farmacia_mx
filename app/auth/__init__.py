from flask import Blueprint

auth_bp = Blueprint("auth", __name__)

from app.auth import routes  # noqa: E402, F401
from app.auth import usuarios_routes  # noqa: E402, F401
