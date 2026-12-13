import click
from flask import Flask, g, render_template, request, session
from flask_wtf.csrf import CSRFProtect
from werkzeug.security import generate_password_hash

from app import db
from app.config import Config

csrf = CSRFProtect()


def _cargar_sucursal_activa(sucursal_id):
    if sucursal_id is None:
        return None
    return db.query_one(
        """
        SELECT
            id,
            clave,
            nombre,
            direccion,
            telefono,
            responsable_sanitario,
            cedula_responsable,
            aviso_funcionamiento,
            es_matriz,
            activa
        FROM sucursales
        WHERE id = %s AND activa = 1
        LIMIT 1
        """,
        (sucursal_id,),
    )


def create_app(config_object=None):
    app = Flask(__name__)
    app.config.from_object(config_object or Config)

    csrf.init_app(app)
    db.init_app(app)

    @app.before_request
    def load_logged_in_user():
        g.user = None
        g.sucursal_activa_id = None
        g.sucursal_activa = None
        g.sucursales_selector = []

        if request.endpoint == "static":
            return

        user_id = session.get("user_id")
        if not user_id:
            return

        user = db.query_one(
            """
            SELECT
                u.id,
                u.sucursal_id,
                u.rol_id,
                u.nombre_completo,
                u.username,
                u.email,
                u.cedula_profesional,
                u.acceso_todas_sucursales,
                u.activo,
                u.ultimo_acceso,
                r.clave AS rol_clave,
                r.nombre AS rol_nombre,
                r.es_rol_matriz
            FROM usuarios u
            INNER JOIN roles r ON r.id = u.rol_id
            WHERE u.id = %s AND u.activo = 1
            LIMIT 1
            """,
            (user_id,),
        )

        if user is None:
            session.clear()
            return

        g.user = user

        if user["acceso_todas_sucursales"] or user["es_rol_matriz"]:
            g.sucursales_selector = db.query_all(
                """
                SELECT id, clave, nombre, es_matriz
                FROM sucursales
                WHERE activa = 1
                ORDER BY es_matriz DESC, id ASC
                """
            )
            candidata_id = session.get("sucursal_activa_id") or user["sucursal_id"]
            sucursal = _cargar_sucursal_activa(candidata_id)
            if sucursal is None and user["sucursal_id"] is not None:
                sucursal = _cargar_sucursal_activa(user["sucursal_id"])
            if sucursal is None and g.sucursales_selector:
                sucursal = _cargar_sucursal_activa(g.sucursales_selector[0]["id"])

            if sucursal is not None:
                g.sucursal_activa = sucursal
                g.sucursal_activa_id = sucursal["id"]
                session["sucursal_activa_id"] = sucursal["id"]
        else:
            # Para usuarios de sucursal, la sucursal se fija estrictamente en servidor
            sucursal_fija_id = user["sucursal_id"]
            g.sucursal_activa_id = sucursal_fija_id
            session["sucursal_activa_id"] = sucursal_fija_id
            g.sucursal_activa = _cargar_sucursal_activa(sucursal_fija_id)

    @app.errorhandler(403)
    def handle_forbidden(error):
        return render_template("errors/403.html"), 403

    from app.auth import auth_bp
    from app.catalogo import catalogo_bp
    from app.clientes import clientes_bp
    from app.compras import compras_bp
    from app.inventario import inventario_bp
    from app.pos import pos_bp
    from app.recetas import recetas_bp
    from app.reportes import reportes_bp
    from app.sucursales import sucursales_bp
    from app.traspasos import traspasos_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(sucursales_bp)
    app.register_blueprint(catalogo_bp)
    app.register_blueprint(inventario_bp)
    app.register_blueprint(pos_bp)
    app.register_blueprint(recetas_bp)
    app.register_blueprint(clientes_bp)
    app.register_blueprint(compras_bp)
    app.register_blueprint(traspasos_bp)
    app.register_blueprint(reportes_bp)

    @app.cli.command("seed-passwords")
    def seed_passwords_command():
        """Asigna el hash seguro de Farmacia2026! a todos los usuarios."""
        usuarios = db.query_all("SELECT id, username FROM usuarios ORDER BY id ASC")
        if not usuarios:
            click.echo("No se encontraron usuarios en la tabla usuarios.")
            return

        with db.transaction():
            for u in usuarios:
                password_hash = generate_password_hash("Farmacia2026!")
                db.execute(
                    "UPDATE usuarios SET password_hash = %s WHERE id = %s",
                    (password_hash, u["id"]),
                    commit=False,
                )

        click.echo(f"Contrasenas actualizadas correctamente para {len(usuarios)} usuarios.")

    return app
