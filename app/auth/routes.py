from flask import flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from app.auth import auth_bp
from app.db import execute, query_all, query_one, transaction
from app.utils.auditoria import registrar_bitacora
from app.utils.permisos import login_required, roles_requeridos


def _es_url_local_segura(url: str | None) -> bool:
    return bool(url and url.startswith("/") and not url.startswith("//"))


def _verificar_password(password_hash: str | None, password: str) -> bool:
    if not password_hash:
        return False
    try:
        return check_password_hash(password_hash, password)
    except ValueError:
        return False


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if g.get("user") is not None:
        return redirect(url_for("auth.dashboard"))

    next_url = request.args.get("next", "")

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        next_url = request.form.get("next", "")

        if not username or not password:
            flash("Ingresa tu usuario y contraseña.", "error")
            return render_template("auth/login.html", username=username, next_url=next_url)

        user = query_one(
            """
            SELECT
                u.id,
                u.sucursal_id,
                u.rol_id,
                u.nombre_completo,
                u.username,
                u.email,
                u.password_hash,
                u.cedula_profesional,
                u.acceso_todas_sucursales,
                u.activo,
                r.clave AS rol_clave,
                r.nombre AS rol_nombre
            FROM usuarios u
            INNER JOIN roles r ON r.id = u.rol_id
            WHERE u.username = %s
            LIMIT 1
            """,
            (username,),
        )

        if user and not user["activo"]:
            registrar_bitacora(
                modulo="AUTH",
                accion="LOGIN_FALLIDO",
                entidad="usuarios",
                entidad_id=user["id"],
                detalle=f"Intento de acceso de usuario inactivo ({username})",
                sucursal_id=user["sucursal_id"],
                usuario_id=user["id"],
            )
            flash("Tu usuario se encuentra inactivo. Contacta al administrador.", "error")
            return render_template("auth/login.html", username=username, next_url=next_url)

        if not user or not _verificar_password(user["password_hash"], password):
            registrar_bitacora(
                modulo="AUTH",
                accion="LOGIN_FALLIDO",
                entidad="usuarios",
                entidad_id=user["id"] if user else None,
                detalle=f"Credenciales inválidas para usuario '{username}'",
                sucursal_id=user["sucursal_id"] if user else None,
                usuario_id=user["id"] if user else None,
            )
            flash("Usuario o contraseña incorrectos.", "error")
            return render_template("auth/login.html", username=username, next_url=next_url)

        session.clear()
        session["user_id"] = user["id"]
        session["sucursal_activa_id"] = user["sucursal_id"]

        with transaction():
            execute(
                "UPDATE usuarios SET ultimo_acceso = NOW() WHERE id = %s",
                (user["id"],),
                commit=False,
            )
            registrar_bitacora(
                modulo="AUTH",
                accion="LOGIN_EXITOSO",
                entidad="usuarios",
                entidad_id=user["id"],
                detalle=f"Inicio de sesión exitoso de {user['username']} ({user['rol_clave']})",
                sucursal_id=user["sucursal_id"],
                usuario_id=user["id"],
                commit=False,
            )

        flash(f"Bienvenido, {user['nombre_completo']}.", "success")
        if _es_url_local_segura(next_url):
            return redirect(next_url)
        return redirect(url_for("auth.dashboard"))

    return render_template("auth/login.html", username="", next_url=next_url)


@auth_bp.route("/logout", methods=["POST"])
def logout():
    user = g.get("user")
    if user is not None:
        registrar_bitacora(
            modulo="AUTH",
            accion="LOGOUT",
            entidad="usuarios",
            entidad_id=user["id"],
            detalle=f"Cierre de sesión de {user['username']}",
            sucursal_id=g.get("sucursal_activa_id"),
            usuario_id=user["id"],
        )

    session.clear()
    flash("Sesión cerrada correctamente.", "info")
    return redirect(url_for("auth.login"))


@auth_bp.route("/", methods=["GET"])
@login_required
def dashboard():
    return render_template("auth/dashboard.html")


@auth_bp.route("/bitacora", methods=["GET"])
@login_required
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE")
def bitacora():
    base_select = """
        SELECT
            b.id,
            b.fecha,
            b.modulo,
            b.accion,
            b.entidad,
            b.entidad_id,
            b.detalle,
            b.ip_origen,
            u.username,
            u.nombre_completo AS usuario_nombre,
            s.clave AS sucursal_clave,
            s.nombre AS sucursal_nombre
        FROM bitacora_auditoria b
        LEFT JOIN usuarios u ON u.id = b.usuario_id
        LEFT JOIN sucursales s ON s.id = b.sucursal_id
    """

    if g.user["acceso_todas_sucursales"]:
        registros = query_all(
            f"{base_select} ORDER BY b.fecha DESC, b.id DESC LIMIT 100"
        )
    else:
        registros = query_all(
            f"{base_select} WHERE b.sucursal_id = %s ORDER BY b.fecha DESC, b.id DESC LIMIT 100",
            (g.sucursal_activa_id,),
        )

    return render_template("auth/bitacora.html", registros=registros)
