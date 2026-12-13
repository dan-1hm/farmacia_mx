from flask import Blueprint

compras_bp = Blueprint("compras", __name__, url_prefix="/compras")

from app.compras import routes  # noqa: E402, F401
