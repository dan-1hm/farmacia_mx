from flask import flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from app.auth import auth_bp
from app.db import execute, query_all, query_one, transaction
from app.utils.auditoria import registrar_bitacora
from app.utils.permisos import login_required, roles_requeridos, validar_acceso_sucursal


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
                r.nombre AS rol_nombre,
                r.es_rol_matriz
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
        session["sucursal_elegida"] = not bool(user["es_rol_matriz"])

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

        if user["es_rol_matriz"] and not session.get("sucursal_elegida"):
            if _es_url_local_segura(next_url):
                return redirect(url_for("sucursales.seleccionar", next=next_url))
            return redirect(url_for("sucursales.seleccionar"))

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
    from app.reportes.services import obtener_datos_dashboard

    dias_raw = request.args.get("dias", "30").strip()
    dias_grafica = 7 if dias_raw == "7" else 30

    datos = (
        obtener_datos_dashboard(g.user, g.sucursal_activa_id, dias_grafica=dias_grafica)
        if g.get("sucursal_activa_id") is not None
        else None
    )
    return render_template("auth/dashboard.html", datos=datos)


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

    sucursal_filtro_raw = request.args.get("sucursal_id", "").strip()
    sucursal_filtro_id = None

    if g.user["acceso_todas_sucursales"]:
        if sucursal_filtro_raw:
            try:
                sucursal_filtro_id = int(sucursal_filtro_raw)
            except ValueError:
                sucursal_filtro_id = None

        if sucursal_filtro_id is not None:
            registros = query_all(
                f"{base_select} WHERE b.sucursal_id = %s ORDER BY b.fecha DESC, b.id DESC LIMIT 100",
                (sucursal_filtro_id,),
            )
        else:
            registros = query_all(
                f"{base_select} ORDER BY b.fecha DESC, b.id DESC LIMIT 100"
            )
        sucursales = query_all(
            "SELECT id, clave, nombre FROM sucursales ORDER BY es_matriz DESC, id ASC"
        )
    else:
        if sucursal_filtro_raw:
            validar_acceso_sucursal(sucursal_filtro_raw)

        registros = query_all(
            f"{base_select} WHERE b.sucursal_id = %s ORDER BY b.fecha DESC, b.id DESC LIMIT 100",
            (g.sucursal_activa_id,),
        )
        sucursales = []

    return render_template(
        "auth/bitacora.html",
        registros=registros,
        sucursales=sucursales,
        sucursal_filtro_id=sucursal_filtro_id,
    )
