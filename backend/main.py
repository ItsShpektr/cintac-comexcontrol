from __future__ import annotations
from io import BytesIO
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from threading import Lock
from time import monotonic
from sqlalchemy.exc import IntegrityError
from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, inspect, text
from sqlalchemy.orm import Session

import models
import schemas
from config import get_settings
from database import Base, SessionLocal, engine, get_db
from security import (
    create_access_token,
    get_current_user,
    hash_password,
    password_needs_rehash,
    require_roles,
    verify_password,
)
from tariff_service import activate_version, create_tariff_version, seed_initial_tariffs


settings = get_settings()

LOGIN_WINDOW_SECONDS = 600
LOGIN_MAX_ATTEMPTS = 8
_login_attempts: dict[str, list[float]] = {}
_login_lock = Lock()


def enforce_login_rate_limit(identifier: str):
    now = monotonic()
    with _login_lock:
        recent = [ts for ts in _login_attempts.get(identifier, []) if now - ts < LOGIN_WINDOW_SECONDS]
        _login_attempts[identifier] = recent
        if len(recent) >= LOGIN_MAX_ATTEMPTS:
            raise HTTPException(status_code=429, detail="Demasiados intentos de acceso. Intente nuevamente más tarde")


def record_failed_login(identifier: str):
    with _login_lock:
        _login_attempts.setdefault(identifier, []).append(monotonic())


def clear_login_attempts(identifier: str):
    with _login_lock:
        _login_attempts.pop(identifier, None)


PUERTOS_CHILE = {
    "san antonio", "valparaiso", "valparaíso", "iquique", "antofagasta",
    "san vicente", "coronel", "lirquen", "lirquén", "mejillones", "arica",
    "puerto montt", "talcahuano", "coquimbo", "caldera", "punta arenas",
}


def inferir_tipo_operacion(
    puerto_origen: str,
    pais_origen: str | None,
    puerto_destino: str,
) -> str:
    if (pais_origen or "").strip().casefold() == "chile":
        return "Exportación"
    if puerto_origen.strip().casefold() in PUERTOS_CHILE:
        return "Exportación"
    return "Importación"


def resolver_paises_ruta(
    route: models.Tarifa | None,
    puerto_origen: str,
    puerto_destino: str,
    tipo_operacion: str | None = None,
) -> tuple[str | None, str | None]:
    pais_origen = (getattr(route, "pais_origen", None) or "").strip() or None
    if not pais_origen and (
        puerto_origen.strip().casefold() in PUERTOS_CHILE
        or tipo_operacion == "Exportación"
    ):
        pais_origen = "Chile"

    pais_destino = (getattr(route, "pais_destino", None) or "").strip() or None
    if not pais_destino and (
        puerto_destino.strip().casefold() in PUERTOS_CHILE
        or tipo_operacion == "Importación"
    ):
        pais_destino = "Chile"

    return pais_origen, pais_destino


def formatear_puerto_pais(puerto: str, pais: str | None) -> str:
    return f"{puerto} ({pais})" if pais else puerto


def resolver_contenedor(
    request: schemas.CotizacionRequest,
    routes: list[models.Tarifa],
) -> tuple[str, int, str, str | None]:
    cant_20 = schemas.calcular_contenedores(request.peso_toneladas, "20'", request.volumen_m3)
    cant_40 = schemas.calcular_contenedores(request.peso_toneladas, "40'", request.volumen_m3)

    if request.tipo_contenedor == "20'":
        return "20'", cant_20, "manual", None
    if request.tipo_contenedor == "40'":
        return "40'", cant_40, "manual", None

    valido_20 = (not request.piezas_largas) and (cant_20 <= schemas.MAX_CONTENEDORES_20)
    valido_40 = cant_40 <= schemas.MAX_CONTENEDORES_40

    if not valido_20 and valido_40:
        if request.piezas_largas:
            motivo = f"Asignado automáticamente: {cant_40} × 40' (piezas > 5,8 m exceden el largo de 20')."
        else:
            motivo = f"Asignado automáticamente: {cant_40} × 40' ({cant_20:,} × 20' supera el tope de 24.000 por buque)."
        return "40'", cant_40, "auto", motivo

    if valido_20 and not valido_40:
        motivo = f"Asignado automáticamente: {cant_20} × 20' ({cant_40:,} × 40' supera el tope de 12.000 por buque)."
        return "20'", cant_20, "auto", motivo

    costo_20_min = min(r.tarifa_20_min * cant_20 for r in routes)
    costo_40_min = min(r.tarifa_40_min * cant_40 for r in routes)
    costo_20_max = min(r.tarifa_20_max * cant_20 for r in routes)
    costo_40_max = min(r.tarifa_40_max * cant_40 for r in routes)

    if (costo_40_min, costo_40_max) < (costo_20_min, costo_20_max):
        motivo = (
            f"Asignado automáticamente: {cant_40} × 40' "
            f"(flete desde US${costo_40_min:,.2f}, más económico que {cant_20} × 20' desde US${costo_20_min:,.2f})."
        )
        return "40'", cant_40, "auto", motivo

    motivo = (
        f"Asignado automáticamente: {cant_20} × 20' "
        f"(flete desde US${costo_20_min:,.2f}, más económico que {cant_40} × 40' desde US${costo_40_min:,.2f})."
    )
    return "20'", cant_20, "auto", motivo


def ensure_cotizacion_columns():
    inspector = inspect(engine)
    if "cotizaciones" not in inspector.get_table_names():
        return

    existing = {column["name"] for column in inspector.get_columns("cotizaciones")}
    statements = []
    if "referencia" not in existing:
        statements.append("ALTER TABLE cotizaciones ADD COLUMN referencia VARCHAR(30)")
    if "tipo_operacion" not in existing:
        statements.append(
            "ALTER TABLE cotizaciones ADD COLUMN tipo_operacion VARCHAR(20) DEFAULT 'Importación'"
        )
    if "flete_local_usd" not in existing:
        statements.append("ALTER TABLE cotizaciones ADD COLUMN flete_local_usd FLOAT")
    if "gastos_puerto_usd" not in existing:
        statements.append("ALTER TABLE cotizaciones ADD COLUMN gastos_puerto_usd FLOAT")

    if statements:
        with engine.begin() as connection:
            for statement in statements:
                connection.execute(text(statement))


def bootstrap_admin(db: Session):
    if not settings.bootstrap_admin_email or not settings.bootstrap_admin_password:
        return
    if len(settings.bootstrap_admin_password) < 10:
        raise RuntimeError("BOOTSTRAP_ADMIN_PASSWORD debe tener al menos 10 caracteres")
    existing = db.query(models.Usuario).filter(func.lower(models.Usuario.email) == settings.bootstrap_admin_email.lower()).first()
    if existing:
        return
    user = models.Usuario(
        nombre=settings.bootstrap_admin_name or "Administrador ComexControl",
        email=settings.bootstrap_admin_email.lower(),
        password_hash=hash_password(settings.bootstrap_admin_password),
        rol="Administrador",
    )
    db.add(user)
    db.commit()


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(bind=engine)
    ensure_cotizacion_columns()
    db = SessionLocal()
    try:
        bootstrap_admin(db)
        excel_path = Path(__file__).resolve().parent / "Cotizador - Calculadora.xlsx"
        seed_initial_tariffs(db, excel_path)
    finally:
        db.close()
    yield


app = FastAPI(
    title=settings.app_name,
    version="2.0.0",
    docs_url="/docs" if settings.environment.lower() != "production" else None,
    redoc_url=None,
    lifespan=lifespan,
)


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if settings.environment.lower() == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


def audit(db: Session, user_id: int | None, action: str, resource: str, resource_id=None, detail: str | None = None):
    db.add(models.Auditoria(
        usuario_id=user_id,
        accion=action,
        recurso=resource,
        recurso_id=str(resource_id) if resource_id is not None else None,
        detalle=detail,
    ))


@app.get("/")
def home():
    return {"message": "API ComexControl activa"}


@app.get("/api/health")
def health_check(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        return {"status": "OK", "version": "2.0.0", "database": "OK"}
    except Exception:
        raise HTTPException(status_code=503, detail="Servicio temporalmente no disponible")


@app.post("/api/login", response_model=schemas.Token)
def login(user: schemas.UsuarioLogin, request: Request, db: Session = Depends(get_db)):
    client_ip = request.client.host if request.client else "unknown"
    identifier = f"{client_ip}:{user.email.lower()}"
    enforce_login_rate_limit(identifier)
    db_user = db.query(models.Usuario).filter(func.lower(models.Usuario.email) == user.email.lower()).first()
    if not db_user or not verify_password(user.password, db_user.password_hash):
        record_failed_login(identifier)
        raise HTTPException(status_code=401, detail="Credenciales incorrectas")

    clear_login_attempts(identifier)
    if password_needs_rehash(db_user.password_hash):
        db_user.password_hash = hash_password(user.password)
        db.commit()

    audit(db, db_user.id, "LOGIN", "sesion", detail="Inicio de sesión exitoso")
    db.commit()
    return {
        "access_token": create_access_token(db_user),
        "token_type": "bearer",
        "rol": db_user.rol,
        "nombre": db_user.nombre,
    }


@app.get("/api/me", response_model=schemas.UsuarioPublico)
def me(current_user: models.Usuario = Depends(get_current_user)):
    return current_user


@app.get("/api/tariffs/active")
def ver_tarifario(
    current_user: models.Usuario = Depends(
        require_roles(
            "Analista COMEX",
            "Jefatura COMEX",
            "Administrador"
        )
    ),
    db: Session = Depends(get_db),
):
    version = db.query(models.VersionTarifa).filter(
        models.VersionTarifa.estado == "ACTIVA"
    ).first()

    if not version:
        return {
            "version_id": None,
            "archivo": None,
            "tarifas": []
        }

    tarifas = db.query(models.Tarifa).filter(
        models.Tarifa.version_id == version.id
    ).order_by(
        models.Tarifa.puerto_origen,
        models.Tarifa.puerto_destino
    ).all()

    return {
        "version_id": version.id,
        "archivo": version.nombre_archivo,
        "tarifas": [
            {
                "clave": f"{t.puerto_origen}|{t.puerto_destino}",
                "origen": t.puerto_origen,
                "pais": t.pais_origen,
                "destino": t.puerto_destino,
                "tipo_ruta": t.tipo_ruta,
                "tarifa_20_min": t.tarifa_20_min,
                "tarifa_20_max": t.tarifa_20_max,
                "tarifa_40_min": t.tarifa_40_min,
                "tarifa_40_max": t.tarifa_40_max,
                "transito_min": t.transito_min,
                "transito_max": t.transito_max,
                "fuente": t.fuente
            }
            for t in tarifas
        ]
    }


@app.get("/api/routes")
def routes(
    _: models.Usuario = Depends(require_roles("Analista COMEX")),
    db: Session = Depends(get_db),
):
    active = db.query(models.VersionTarifa).filter(models.VersionTarifa.estado == "ACTIVA").first()
    if not active:
        return {"version_id": None, "origenes": [], "destinos": [], "rutas": []}
    rows = db.query(models.Tarifa).filter(models.Tarifa.version_id == active.id).all()
    route_map = {}
    for row in rows:
        key = (row.puerto_origen, row.puerto_destino)
        if key not in route_map:
            route_map[key] = inferir_tipo_operacion(
                row.puerto_origen,
                row.pais_origen,
                row.puerto_destino,
            )
    route_pairs = sorted(route_map)
    return {
        "version_id": active.id,
        "origenes": sorted({row.puerto_origen for row in rows}),
        "destinos": sorted({row.puerto_destino for row in rows}),
        "rutas": [
            {
                "origen": origin,
                "destino": destination,
                "tipo_operacion": route_map[(origin, destination)],
            }
            for origin, destination in route_pairs
        ],
    }


@app.post("/api/cotizar")
def cotizar_flete(
    request: schemas.CotizacionRequest,
    current_user: models.Usuario = Depends(require_roles("Analista COMEX")),
    db: Session = Depends(get_db),
):
    active = db.query(models.VersionTarifa).filter(models.VersionTarifa.estado == "ACTIVA").first()
    if not active:
        raise HTTPException(status_code=409, detail="No existe una versión activa de tarifas")

    routes = db.query(models.Tarifa).filter(
        models.Tarifa.version_id == active.id,
        func.lower(models.Tarifa.puerto_origen) == request.puerto_origen.lower(),
        func.lower(models.Tarifa.puerto_destino) == request.puerto_destino.lower(),
    ).all()
    if not routes:
        raise HTTPException(status_code=404, detail="Ruta no encontrada en la versión activa de tarifas")

    tipo_operacion = request.tipo_operacion or inferir_tipo_operacion(
        routes[0].puerto_origen,
        routes[0].pais_origen,
        routes[0].puerto_destino,
    )
    pais_origen, pais_destino = resolver_paises_ruta(
        routes[0],
        request.puerto_origen,
        request.puerto_destino,
        tipo_operacion,
    )

    contenedor_elegido, cantidad, modo_contenedor, motivo_contenedor = resolver_contenedor(
        request, routes
    )
    valor_carga = request.valor_carga_usd or 0.0
    flete_local = request.flete_local_usd or 0.0
    gastos_puerto = request.gastos_puerto_usd or 0.0
    alternatives = []
    for route in routes:
        if contenedor_elegido == "20'":
            unit_min, unit_max = route.tarifa_20_min, route.tarifa_20_max
        else:
            unit_min, unit_max = route.tarifa_40_min, route.tarifa_40_max

        flete_min = round(unit_min * cantidad, 2)
        flete_max = round(unit_max * cantidad, 2)
        subtotal_logistico_min = round(flete_min + flete_local + gastos_puerto, 2)
        subtotal_logistico_max = round(flete_max + flete_local + gastos_puerto, 2)
        total_min = round(subtotal_logistico_min + valor_carga, 2)
        total_max = round(subtotal_logistico_max + valor_carga, 2)
        item = {
            "tarifa_id": route.id,
            "tipo_ruta": route.tipo_ruta,
            "tarifa_min_usd": unit_min,
            "tarifa_max_usd": unit_max,
            "flete_min_usd": flete_min,
            "flete_max_usd": flete_max,
            "flete_local_usd": request.flete_local_usd,
            "gastos_puerto_usd": request.gastos_puerto_usd,
            "subtotal_logistico_min_usd": subtotal_logistico_min,
            "subtotal_logistico_max_usd": subtotal_logistico_max,
            "valor_carga_usd": request.valor_carga_usd,
            "total_min_usd": total_min,
            "total_max_usd": total_max,
            "transito_min_dias": route.transito_min + request.contingencia_dias,
            "transito_max_dias": route.transito_max + request.contingencia_dias,
            "transito_base_min_dias": route.transito_min,
            "transito_base_max_dias": route.transito_max,
            "fuente": route.fuente or "Sin fuente indicada",
        }
        if request.tipo_cambio_clp_usd:
            item["flete_min_clp"] = round(flete_min * request.tipo_cambio_clp_usd)
            item["flete_max_clp"] = round(flete_max * request.tipo_cambio_clp_usd)
            item["total_min_clp"] = round(total_min * request.tipo_cambio_clp_usd)
            item["total_max_clp"] = round(total_max * request.tipo_cambio_clp_usd)
        alternatives.append(item)

    response = {
        "version_id": active.id,
        "version_archivo": active.nombre_archivo,
        "tipo_operacion": tipo_operacion,
        "puerto_origen": request.puerto_origen,
        "pais_origen": pais_origen,
        "puerto_destino": request.puerto_destino,
        "pais_destino": pais_destino,
        "tipo_contenedor": contenedor_elegido,
        "modo_contenedor": modo_contenedor,
        "motivo_contenedor": motivo_contenedor,
        "peso_toneladas": request.peso_toneladas,
        "volumen_m3": request.volumen_m3,
        "piezas_largas": request.piezas_largas,
        "cantidad_contenedores": cantidad,
        "contingencia_dias": request.contingencia_dias,
        "tipo_cambio_clp_usd": request.tipo_cambio_clp_usd,
        "valor_carga_usd": request.valor_carga_usd,
        "flete_local_usd": request.flete_local_usd,
        "gastos_puerto_usd": request.gastos_puerto_usd,
        "alternativas": alternatives,
    }

    quote = models.Cotizacion(
        usuario_id=current_user.id,
        version_id=active.id,
        tipo_operacion=tipo_operacion,
        puerto_origen=request.puerto_origen,
        puerto_destino=request.puerto_destino,
        tipo_contenedor=contenedor_elegido,
        peso_toneladas=request.peso_toneladas,
        cantidad_contenedores=cantidad,
        contingencia_dias=request.contingencia_dias,
        tipo_cambio_clp_usd=request.tipo_cambio_clp_usd,
        flete_local_usd=request.flete_local_usd,
        gastos_puerto_usd=request.gastos_puerto_usd,
        resultado_json=response,
    )
    db.add(quote)
    db.flush()

    referencia = f"COT-{datetime.now(timezone.utc).year}-{quote.id:04d}"
    quote.referencia = referencia
    response["cotizacion_id"] = quote.id
    response["referencia"] = referencia
    quote.resultado_json = dict(response)

    audit(
        db,
        current_user.id,
        "COTIZAR",
        "cotizacion",
        quote.id,
        f"{referencia} | {tipo_operacion}: {request.puerto_origen} → {request.puerto_destino} ({cantidad}x{contenedor_elegido} {modo_contenedor})",
    )
    db.commit()
    return response


@app.get("/api/history")
def history(
    referencia: str | None = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    tipo_operacion: str | None = None,
    current_user: models.Usuario = Depends(require_roles("Analista COMEX", "Jefatura COMEX", "Administrador")),
    db: Session = Depends(get_db),
):
    query = db.query(models.Cotizacion)
    if current_user.rol == "Analista COMEX":
        query = query.filter(models.Cotizacion.usuario_id == current_user.id)

    if referencia and referencia.strip():
        referencia_limpia = referencia.strip().lstrip("#")
        if referencia_limpia.isdigit():
            query = query.filter(
                (models.Cotizacion.id == int(referencia_limpia))
                | (models.Cotizacion.referencia.ilike(f"%{referencia_limpia}%"))
            )
        else:
            query = query.filter(
                models.Cotizacion.referencia.ilike(f"%{referencia_limpia}%")
            )

    if tipo_operacion in ("Importación", "Exportación"):
        query = query.filter(models.Cotizacion.tipo_operacion == tipo_operacion)

    if fecha_desde:
        query = query.filter(
            models.Cotizacion.created_at >= datetime.combine(fecha_desde, time.min)
        )

    if fecha_hasta:
        query = query.filter(
            models.Cotizacion.created_at
            < datetime.combine(fecha_hasta + timedelta(days=1), time.min)
        )

    limite = 200 if any((referencia, fecha_desde, fecha_hasta, tipo_operacion)) else 50
    rows = query.order_by(models.Cotizacion.created_at.desc()).limit(limite).all()

    version_ids = {row.version_id for row in rows if row.version_id is not None}
    tarifas_map: dict[tuple[int, str, str], models.Tarifa] = {}
    if version_ids:
        for tarifa in db.query(models.Tarifa).filter(
            models.Tarifa.version_id.in_(version_ids)
        ).all():
            tarifas_map[
                (
                    tarifa.version_id,
                    tarifa.puerto_origen.lower(),
                    tarifa.puerto_destino.lower(),
                )
            ] = tarifa

    items = []
    for row in rows:
        datos = row.resultado_json or {}
        pais_origen = datos.get("pais_origen")
        pais_destino = datos.get("pais_destino")
        if not pais_origen or not pais_destino:
            tarifa_ref = tarifas_map.get(
                (row.version_id, row.puerto_origen.lower(), row.puerto_destino.lower())
            )
            calc_origen, calc_destino = resolver_paises_ruta(
                tarifa_ref,
                row.puerto_origen,
                row.puerto_destino,
                row.tipo_operacion,
            )
            pais_origen = pais_origen or calc_origen
            pais_destino = pais_destino or calc_destino

        origen_label = formatear_puerto_pais(row.puerto_origen, pais_origen)
        destino_label = formatear_puerto_pais(row.puerto_destino, pais_destino)
        items.append({
            "id": row.id,
            "referencia": row.referencia or f"COT-{row.created_at.year}-{row.id:04d}",
            "tipo_operacion": row.tipo_operacion or "Importación",
            "usuario": row.usuario.nombre if row.usuario else "Desconocido",
            "ruta": f"{origen_label} → {destino_label}",
            "pais_origen": pais_origen,
            "pais_destino": pais_destino,
            "contenedor": row.tipo_contenedor,
            "cantidad": row.cantidad_contenedores,
            "peso_toneladas": row.peso_toneladas,
            "flete_local_usd": row.flete_local_usd,
            "gastos_puerto_usd": row.gastos_puerto_usd,
            "version_id": row.version_id,
            "created_at": row.created_at,
        })
    return items


@app.get("/api/history/{cotizacion_id}/excel")
def descargar_cotizacion_excel(
    cotizacion_id: int,
    current_user: models.Usuario = Depends(
        require_roles(
            "Analista COMEX",
            "Jefatura COMEX",
            "Administrador"
        )
    ),
    db: Session = Depends(get_db),
):
    cotizacion = db.query(models.Cotizacion).filter(models.Cotizacion.id == cotizacion_id).first()
    if (
        cotizacion is None
        or (
            current_user.rol == "Analista COMEX"
            and cotizacion.usuario_id != current_user.id
        )
    ):
        raise HTTPException(status_code=404, detail="Cotización no encontrada")

    datos = cotizacion.resultado_json or {}
    alternativas = datos.get("alternativas", [])
    referencia = cotizacion.referencia or f"COT-{cotizacion.created_at.year}-{cotizacion.id:04d}"

    pais_origen = datos.get("pais_origen")
    pais_destino = datos.get("pais_destino")
    if not pais_origen or not pais_destino:
        tarifa_ref = db.query(models.Tarifa).filter(
            models.Tarifa.version_id == cotizacion.version_id,
            func.lower(models.Tarifa.puerto_origen) == cotizacion.puerto_origen.lower(),
            func.lower(models.Tarifa.puerto_destino) == cotizacion.puerto_destino.lower(),
        ).first()
        calc_origen, calc_destino = resolver_paises_ruta(
            tarifa_ref,
            cotizacion.puerto_origen,
            cotizacion.puerto_destino,
            cotizacion.tipo_operacion,
        )
        pais_origen = pais_origen or calc_origen
        pais_destino = pais_destino or calc_destino

    def texto_seguro(valor):
        if isinstance(valor, str) and valor.lstrip().startswith(
            ("=", "+", "-", "@")
        ):
            return "'" + valor
        return valor

    libro = Workbook()
    hoja = libro.active
    hoja.title = "Cotizacion"

    def agregar_fila(*valores):
        hoja.append([texto_seguro(v) for v in valores])

    agregar_fila("CINTAC - Cotización marítima")
    agregar_fila("Referencia", referencia)
    agregar_fila("Operación", cotizacion.tipo_operacion or "Importación")
    agregar_fila("Usuario", cotizacion.usuario.nombre)
    agregar_fila("Fecha", cotizacion.created_at.strftime("%d-%m-%Y %H:%M"))
    agregar_fila(
        "Puerto origen",
        formatear_puerto_pais(cotizacion.puerto_origen, pais_origen),
    )
    if pais_origen:
        agregar_fila("País origen", pais_origen)
    agregar_fila(
        "Puerto destino",
        formatear_puerto_pais(cotizacion.puerto_destino, pais_destino),
    )
    if pais_destino:
        agregar_fila("País destino", pais_destino)
    agregar_fila("Contenedor", cotizacion.tipo_contenedor)
    if datos.get("motivo_contenedor"):
        agregar_fila("Selección contenedor", datos["motivo_contenedor"])
    agregar_fila("Peso (ton)", cotizacion.peso_toneladas)
    if datos.get("volumen_m3") is not None:
        agregar_fila("Volumen (m3)", datos["volumen_m3"])
    agregar_fila("Cantidad", cotizacion.cantidad_contenedores)
    agregar_fila("Contingencia (días)", cotizacion.contingencia_dias)
    agregar_fila("Versión de tarifas", cotizacion.version_id)
    agregar_fila(
        "Flete local (USD)",
        cotizacion.flete_local_usd
        if cotizacion.flete_local_usd is not None
        else "No informado",
    )
    agregar_fila(
        "Gastos en puerto (USD)",
        cotizacion.gastos_puerto_usd
        if cotizacion.gastos_puerto_usd is not None
        else "No informado",
    )
    agregar_fila(
        "Valor carga (USD)",
        datos.get("valor_carga_usd")
        if datos.get("valor_carga_usd") is not None
        else "No informado",
    )
    agregar_fila(
        "Tipo de cambio (CLP/USD)",
        cotizacion.tipo_cambio_clp_usd
        if cotizacion.tipo_cambio_clp_usd is not None
        else "No informado",
    )

    agregar_fila()
    agregar_fila(
        "Tipo de ruta",
        "Tarifa mín. USD",
        "Tarifa máx. USD",
        "Flete marítimo mín. USD",
        "Flete marítimo máx. USD",
        "Total referencial mín. USD",
        "Total referencial máx. USD",
        "Tránsito mín.",
        "Tránsito máx.",
    )
    header_row = hoja.max_row

    for alternativa in alternativas:
        agregar_fila(
            alternativa.get("tipo_ruta"),
            alternativa.get("tarifa_min_usd"),
            alternativa.get("tarifa_max_usd"),
            alternativa.get("flete_min_usd"),
            alternativa.get("flete_max_usd"),
            alternativa.get("total_min_usd"),
            alternativa.get("total_max_usd"),
            alternativa.get("transito_min_dias"),
            alternativa.get("transito_max_dias"),
        )

    hoja["A1"].font = Font(bold=True, size=16, color="E86824")
    for celda in hoja[header_row]:
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = PatternFill(fill_type="solid", fgColor="333333")

    for columna in "ABCDEFGHI":
        hoja.column_dimensions[columna].width = 23
    hoja.column_dimensions["A"].width = 29

    archivo = BytesIO()
    libro.save(archivo)
    archivo.seek(0)

    return StreamingResponse(
        archivo,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{referencia}.xlsx"'},
    )


@app.get("/api/admin/users", response_model=list[schemas.UsuarioPublico])
def list_users(
    _: models.Usuario = Depends(require_roles("Administrador")),
    db: Session = Depends(get_db),
):
    return db.query(models.Usuario).order_by(models.Usuario.nombre).all()


@app.post("/api/admin/users", response_model=schemas.UsuarioPublico, status_code=201)
def create_user(
    user: schemas.UsuarioAdminCreate,
    current_user: models.Usuario = Depends(require_roles("Administrador")),
    db: Session = Depends(get_db),
):
    if db.query(models.Usuario).filter(func.lower(models.Usuario.email) == user.email.lower()).first():
        raise HTTPException(status_code=409, detail="El correo ya está registrado")
    new_user = models.Usuario(
        nombre=user.nombre,
        email=user.email.lower(),
        password_hash=hash_password(user.password),
        rol=user.rol,
    )
    db.add(new_user)
    try:
        db.flush()
        audit(db, current_user.id, "CREAR_USUARIO", "usuario", new_user.id, f"Rol: {new_user.rol}")
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="No se pudo crear el usuario: el correo ya existe o el rol no es válido",
        )
    db.refresh(new_user)
    return new_user


@app.delete("/api/admin/users/{user_id}", status_code=204)
def delete_user(
    user_id: int,
    current_user: models.Usuario = Depends(require_roles("Administrador")),
    db: Session = Depends(get_db),
):
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="No puede eliminar su propia cuenta de administrador")

    target = db.query(models.Usuario).filter(models.Usuario.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    db.query(models.Cotizacion).filter(models.Cotizacion.usuario_id == target.id).delete()
    db.query(models.Auditoria).filter(models.Auditoria.usuario_id == target.id).update({"usuario_id": None})
    db.query(models.VersionTarifa).filter(models.VersionTarifa.creada_por_id == target.id).update({"creada_por_id": None})

    deleted_email = target.email
    db.delete(target)
    audit(db, current_user.id, "ELIMINAR_USUARIO", "usuario", user_id, f"Usuario eliminado: {deleted_email}")
    db.commit()
    return None


@app.get("/api/admin/audit")
def audit_log(
    _: models.Usuario = Depends(require_roles("Administrador")),
    db: Session = Depends(get_db),
):
    rows = db.query(models.Auditoria).order_by(models.Auditoria.created_at.desc()).limit(100).all()
    return [{
        "id": row.id,
        "usuario": row.usuario.nombre if row.usuario else "Sistema",
        "accion": row.accion,
        "recurso": row.recurso,
        "recurso_id": row.recurso_id,
        "detalle": row.detalle,
        "created_at": row.created_at,
    } for row in rows]


@app.get("/api/admin/tariff-versions")
def tariff_versions(
    _: models.Usuario = Depends(require_roles("Administrador", "Jefatura COMEX")),
    db: Session = Depends(get_db),
):
    versions = db.query(models.VersionTarifa).order_by(models.VersionTarifa.created_at.desc()).all()
    return [{
        "id": v.id,
        "archivo": v.nombre_archivo,
        "estado": v.estado,
        "total_filas": v.total_filas,
        "filas_validas": v.filas_validas,
        "filas_invalidas": v.filas_invalidas,
        "created_at": v.created_at,
        "activated_at": v.activated_at,
    } for v in versions]


@app.post("/api/admin/tariff-versions", status_code=201)
async def upload_tariff_version(
    file: UploadFile = File(...),
    current_user: models.Usuario = Depends(require_roles("Administrador", "Jefatura COMEX")),
    db: Session = Depends(get_db),
):
    filename = Path(file.filename or "").name
    if not filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="Solo se permiten archivos .xlsx")
    content = await file.read(settings.max_upload_mb * 1024 * 1024 + 1)
    if len(content) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"El archivo supera {settings.max_upload_mb} MB")
    if not content:
        raise HTTPException(status_code=400, detail="El archivo está vacío")

    try:
        version = create_tariff_version(
            db,
            filename=filename,
            content=content,
            created_by_id=current_user.id,
            allow_partial=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    audit(db, current_user.id, "CARGAR_TARIFAS", "version_tarifa", version.id, filename)
    db.commit()
    return {
        "id": version.id,
        "estado": version.estado,
        "filas_validas": version.filas_validas,
        "filas_invalidas": version.filas_invalidas,
        "mensaje": "Archivo validado. Debe activarse explícitamente antes de usarse en el cotizador.",
    }


@app.post("/api/admin/tariff-versions/{version_id}/activate")
def activate_tariff_version(
    version_id: int,
    current_user: models.Usuario = Depends(require_roles("Administrador", "Jefatura COMEX")),
    db: Session = Depends(get_db),
):
    try:
        version = activate_version(db, version_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    audit(db, current_user.id, "ACTIVAR_TARIFAS", "version_tarifa", version.id, version.nombre_archivo)
    db.commit()
    return {"id": version.id, "estado": version.estado, "mensaje": "Versión activada correctamente"}
