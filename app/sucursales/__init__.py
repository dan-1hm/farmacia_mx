from flask import Blueprint

sucursales_bp = Blueprint("sucursales", __name__, url_prefix="/sucursales")

from app.sucursales import routes  # noqa: E402, F401
