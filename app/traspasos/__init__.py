from flask import Blueprint

traspasos_bp = Blueprint("traspasos", __name__, url_prefix="/traspasos")

from app.traspasos import routes  # noqa: E402, F401
