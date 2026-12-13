from flask import Blueprint

recetas_bp = Blueprint("recetas", __name__, url_prefix="/recetas")

from app.recetas import routes  # noqa: E402, F401
