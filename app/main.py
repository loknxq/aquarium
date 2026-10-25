"""Aquarium Monitor web application and session-authenticated API."""

import asyncio
import base64
import binascii
import csv
import hashlib
import hmac
import io
import json
import logging
import re
import secrets
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import delete, desc, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.auth import authenticate_user, create_user, get_user_by_username
from app.core.config import settings
from app.core.passwords import hash_password, validate_password, validate_username, verify_password
from app.core.request_security import RequestSecurityMiddleware
from app.database import Base, get_db, get_engine
from app.models.aquarium import Aquarium, AquariumParameter, Parameter
from app.models.measurement import Measurement
from app.models.user import User
from app.services.recommendations import INHABITANT_PARAMETERS, get_recommendations
from app.utils.validators import validate_measurement_value


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("aquarium")
STATIC_DIR = Path(__file__).resolve().parent / "static"
SECRET_KEY = settings.SECRET_KEY

PARAMETERS_DB = [
    {"name": "temperature", "display_name": "Температура", "unit": "C"},
    {"name": "ph", "display_name": "pH", "unit": ""},
    {"name": "ammonia", "display_name": "Аммиак", "unit": "mg/L"},
    {"name": "nitrites", "display_name": "Нитриты", "unit": "mg/L"},
    {"name": "nitrates", "display_name": "Нитраты", "unit": "mg/L"},
    {"name": "gh", "display_name": "Жесткость GH", "unit": "dGH"},
    {"name": "kh", "display_name": "Жесткость KH", "unit": "dKH"},
    {"name": "co2", "display_name": "CO2", "unit": "mg/L"},
    {"name": "salinity", "display_name": "Соленость", "unit": "SG"},
    {"name": "calcium", "display_name": "Кальций", "unit": "mg/L"},
    {"name": "magnesium", "display_name": "Магний", "unit": "mg/L"},
    {"name": "phosphates", "display_name": "Фосфаты", "unit": "mg/L"},
]


async def init_parameters(db: AsyncSession):
    existing = set((await db.execute(select(Parameter.name))).scalars())
    for parameter in PARAMETERS_DB:
        if parameter["name"] not in existing:
            db.add(Parameter(**parameter))
    await db.flush()


async def startup():
    async with get_engine().begin() as connection:
        if connection.dialect.name == "postgresql":
            # Coordinate schema creation and seeding between cold starts.
            await connection.execute(text("SELECT pg_advisory_xact_lock(4286026711472341)"))
        await connection.run_sync(Base.metadata.create_all)
        if connection.dialect.name == "postgresql":
            # create_all does not upgrade the column in existing deployments.
            legacy_precision = await connection.scalar(text("""
                SELECT format_type(atttypid, atttypmod) = 'numeric(10,2)'
                FROM pg_attribute
                WHERE attrelid = 'measurements'::regclass
                  AND attname = 'value' AND atttypid = 'numeric'::regtype
                  AND NOT attisdropped
            """))
            if legacy_precision:
                await connection.execute(text(
                    "ALTER TABLE measurements ALTER COLUMN value TYPE numeric(12, 4)"
                ))
        async with AsyncSession(bind=connection) as db:
            await init_parameters(db)
    logger.info("Application startup completed")


@asynccontextmanager
async def lifespan(application):
    await startup()
    try:
        yield
    finally:
        await get_engine().dispose()


app = FastAPI(title="Aquarium Monitor API", lifespan=lifespan)
# SessionMiddleware must run before our middleware reads request.session.
app.add_middleware(RequestSecurityMiddleware)
app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    max_age=settings.SESSION_MAX_AGE,
    https_only=settings.secure_cookies,
    same_site="lax",
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # Do not echo submitted passwords or request bodies in validation responses.
    details = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
    return JSONResponse({"error": "Некорректные параметры запроса", "detail": details}, status_code=422)


def authentication_stamp(user: User) -> str:
    return hmac.new(SECRET_KEY.encode(), user.password_hash.encode(), hashlib.sha256).hexdigest()


def authenticate_session(request: Request, user: User) -> None:
    # Preserve the CSRF token that the browser has already obtained.
    request.session["user_id"] = user.id
    request.session["auth_version"] = authentication_stamp(user)


async def get_current_user(request: Request, db: AsyncSession):
    user_id = request.session.get("user_id")
    stamp = request.session.get("auth_version")
    if type(user_id) is not int or not isinstance(stamp, str):
        return None
    user = (await db.execute(select(User).where(User.id == user_id, User.is_active.is_(True)))).scalar_one_or_none()
    if user is None or not hmac.compare_digest(stamp.encode(), authentication_stamp(user).encode()):
        return None
    return user


async def require_user(request: Request, db: AsyncSession) -> User:
    user = await get_current_user(request, db)
    if user is None:
        raise HTTPException(401, "Не авторизован")
    return user


async def owned_aquarium(request: Request, db: AsyncSession, aquarium_id: int, lock: bool = False) -> Aquarium:
    user = await require_user(request, db)
    query = select(Aquarium).where(Aquarium.id == aquarium_id, Aquarium.user_id == user.id)
    if lock:
        # PostgreSQL serializes concurrent updates for the same aquarium.
        query = query.with_for_update()
    aquarium = (await db.execute(query)).scalar_one_or_none()
    if aquarium is None:
        raise HTTPException(404, "Аквариум не найден")
    return aquarium


def parse_date(value: str, field_name: str) -> date:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise HTTPException(422, f"{field_name}: ожидается дата в формате YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(422, f"{field_name}: некорректная дата") from exc


def date_range(start_date: Optional[str], end_date: Optional[str]):
    start = parse_date(start_date, "start_date") if start_date is not None else None
    end = parse_date(end_date, "end_date") if end_date is not None else None
    if start is not None and end is not None and start > end:
        raise HTTPException(422, "Начальная дата не может быть позже конечной")
    return start, end


async def selected_parameters(db: AsyncSession, aquarium_id: int):
    result = await db.execute(
        select(Parameter).join(AquariumParameter, AquariumParameter.parameter_id == Parameter.id)
        .where(AquariumParameter.aquarium_id == aquarium_id).distinct().order_by(Parameter.id)
    )
    return result.scalars().all()


async def measurement_rows(db: AsyncSession, aquarium_id: int, start=None, end=None):
    query = select(Measurement, Parameter).join(Parameter, Parameter.id == Measurement.parameter_id)
    query = query.where(Measurement.aquarium_id == aquarium_id)
    if start is not None:
        query = query.where(Measurement.date >= start)
    if end is not None:
        query = query.where(Measurement.date <= end)
    return (await db.execute(query.order_by(Measurement.date, Measurement.id))).all()


def validate_photo(photo: Optional[str]) -> Optional[str]:
    if not photo or not photo.strip():
        return None
    photo = photo.strip()
    if any(ord(char) < 32 or ord(char) == 127 or char.isspace() or char in "<>\"'" for char in photo):
        raise HTTPException(400, "Некорректный адрес фотографии")
    if photo.startswith("data:"):
        match = re.fullmatch(r"data:image/(png|jpeg|webp|gif);base64,([A-Za-z0-9+/]*={0,2})", photo)
        if match is None:
            raise HTTPException(400, "Разрешены фотографии PNG, JPEG, WebP и GIF")
        try:
            content = base64.b64decode(match.group(2), validate=True)
        except (ValueError, binascii.Error) as exc:
            raise HTTPException(400, "Некорректные данные фотографии") from exc
        if not content or len(content) > 2 * 1024 * 1024:
            raise HTTPException(400, "Размер фотографии должен быть не более 2 МБ")
        kind = match.group(1)
        signatures = {
            "png": content.startswith(b"\x89PNG\r\n\x1a\n"),
            "jpeg": content.startswith(b"\xff\xd8\xff"),
            "gif": content.startswith((b"GIF87a", b"GIF89a")),
            "webp": content.startswith(b"RIFF") and content[8:12] == b"WEBP",
        }
        if not signatures[kind]:
            raise HTTPException(400, "Формат содержимого фотографии не соответствует её типу")
        return photo
    try:
        parsed = urlsplit(photo)
        if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError
        _ = parsed.port
    except ValueError as exc:
        raise HTTPException(400, "Для фотографии требуется HTTP(S) URL или изображение") from exc
    if len(photo) > 2048:
        raise HTTPException(400, "Слишком длинный адрес фотографии")
    return photo


def unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def reject_json_constant(value):
    raise ValueError("non-finite JSON number")


# HTML pages contain no private data. Their API requests enforce ownership.
@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/login")
async def login_page():
    return FileResponse(STATIC_DIR / "login.html")


@app.get("/register")
async def register_page():
    return FileResponse(STATIC_DIR / "register.html")


@app.get("/dashboard")
async def dashboard_page():
    return FileResponse(STATIC_DIR / "dashboard.html")


@app.get("/aquarium/create")
async def create_aquarium_page():
    return FileResponse(STATIC_DIR / "aquarium_create.html")


@app.get("/profile")
async def profile_page():
    return FileResponse(STATIC_DIR / "profile.html")


@app.get("/aquarium/{aquarium_id}")
async def aquarium_detail_page(aquarium_id: int):
    return FileResponse(STATIC_DIR / "aquarium_detail.html")


@app.get("/health/live")
async def health_live():
    return {"status": "ok"}


@app.get("/health")
async def health(db: AsyncSession = Depends(get_db)):
    try:
        await asyncio.wait_for(
            db.execute(text("SELECT 1")), timeout=12 if settings.vercel_deployed else 2
        )
    except Exception:
        # Driver connection failures and timed-out queries all mean not ready.
        # Do not put connection strings or driver exception text in the response.
        logger.warning("Database readiness check failed")
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return {"status": "ok", "database": "ok"}


@app.get("/api/csrf")
async def csrf(request: Request):
    token = request.session.get("csrf_token")
    if not isinstance(token, str) or not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf_token"] = token
    return {"csrf_token": token}


@app.get("/api/user")
async def get_user(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    return {"id": user.id, "username": user.username}


@app.post("/api/register")
async def register(request: Request, username: str = Form(...), password: str = Form(...), db: AsyncSession = Depends(get_db)):
    try:
        username = validate_username(username)
        validate_password(password)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if await get_user_by_username(db, username) is not None:
        raise HTTPException(400, "Пользователь уже существует")
    try:
        user = await create_user(db, username, password)
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(400, "Пользователь уже существует") from exc
    authenticate_session(request, user)
    return {"success": True, "user_id": user.id, "username": user.username}


@app.post("/api/login")
async def login(request: Request, username: str = Form(...), password: str = Form(...), db: AsyncSession = Depends(get_db)):
    user = await authenticate_user(db, username, password)
    if user is None:
        raise HTTPException(401, "Неверный логин или пароль")
    authenticate_session(request, user)
    return {"success": True, "user_id": user.id, "username": user.username}


@app.post("/api/logout")
async def logout(request: Request):
    request.session.pop("user_id", None)
    request.session.pop("auth_version", None)
    return {"success": True}


@app.get("/api/aquariums")
async def get_aquariums(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    aquariums = (await db.execute(select(Aquarium).where(Aquarium.user_id == user.id).order_by(Aquarium.id))).scalars().all()
    return [{
        "id": aquarium.id, "name": aquarium.name,
        "created_at": aquarium.created_at.isoformat() if aquarium.created_at else None,
        "inhabitants": aquarium.inhabitants, "photo": aquarium.photo,
    } for aquarium in aquariums]


@app.post("/api/aquariums")
async def create_aquarium(
    request: Request, name: str = Form(...), inhabitants: str = Form(...),
    parameters: List[int] = Form(...), photo: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db),
):
    user = await require_user(request, db)
    name = name.strip()
    if not name:
        raise HTTPException(400, "Название аквариума не может быть пустым")
    if len(name) > 100:
        raise HTTPException(400, "Название аквариума не должно превышать 100 символов")
    if inhabitants not in INHABITANT_PARAMETERS:
        raise HTTPException(400, "Неизвестный тип обитателей аквариума")
    if not parameters or len(parameters) != len(set(parameters)):
        raise HTTPException(400, "Выберите параметры без повторений")
    existing_ids = set((await db.execute(select(Parameter.id).where(Parameter.id.in_(parameters)))).scalars())
    if existing_ids != set(parameters):
        raise HTTPException(400, "Выбран неизвестный параметр")
    photo = validate_photo(photo)
    aquarium = Aquarium(name=name, user_id=user.id, inhabitants=inhabitants, photo=photo)
    db.add(aquarium)
    try:
        await db.flush()
        for parameter_id in parameters:
            db.add(AquariumParameter(aquarium_id=aquarium.id, parameter_id=parameter_id))
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "Не удалось сохранить аквариум из-за конфликта данных") from exc
    return {"id": aquarium.id, "name": aquarium.name}


@app.delete("/api/aquariums/{aquarium_id}")
async def delete_aquarium(aquarium_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    aquarium = await owned_aquarium(request, db, aquarium_id, lock=True)
    await db.execute(delete(Aquarium).where(Aquarium.id == aquarium.id))
    await db.commit()
    return {"success": True}


@app.get("/api/aquariums/{aquarium_id}")
async def get_aquarium(aquarium_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    aquarium = await owned_aquarium(request, db, aquarium_id)
    parameters = await selected_parameters(db, aquarium_id)
    return {
        "id": aquarium.id, "name": aquarium.name, "inhabitants": aquarium.inhabitants,
        "photo": aquarium.photo,
        "parameters": [{"id": p.id, "name": p.name, "display_name": p.display_name, "unit": p.unit} for p in parameters],
    }


@app.get("/api/parameters")
async def get_parameters_api(db: AsyncSession = Depends(get_db)):
    parameters = (await db.execute(select(Parameter).order_by(Parameter.id))).scalars().all()
    return [{"id": p.id, "name": p.name, "display_name": p.display_name, "unit": p.unit} for p in parameters]


@app.get("/api/aquariums/{aquarium_id}/measurements")
async def get_measurements(
    aquarium_id: int, request: Request, start_date: Optional[str] = None,
    end_date: Optional[str] = None, db: AsyncSession = Depends(get_db),
):
    await owned_aquarium(request, db, aquarium_id)
    start, end = date_range(start_date, end_date)
    rows = await measurement_rows(db, aquarium_id, start, end)
    return [{
        "id": measurement.id, "date": measurement.date.isoformat(),
        "parameter": parameter.name, "parameter_display": parameter.display_name,
        "value": float(measurement.value), "unit": parameter.unit,
    } for measurement, parameter in rows]


@app.post("/api/aquariums/{aquarium_id}/measurements")
async def add_measurement(
    request: Request, aquarium_id: int, date_str: str = Form(...),
    values: str = Form(...), db: AsyncSession = Depends(get_db),
):
    await owned_aquarium(request, db, aquarium_id, lock=True)
    measurement_date = parse_date(date_str, "date_str")
    try:
        values_dict = json.loads(values, object_pairs_hook=unique_json_object, parse_constant=reject_json_constant)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(400, "Неверный формат данных измерений") from exc
    if not isinstance(values_dict, dict) or not values_dict:
        raise HTTPException(400, "Измерения должны быть непустым JSON-объектом")
    parameters = {p.name: p for p in await selected_parameters(db, aquarium_id)}
    validated_values = []
    for name, value in values_dict.items():
        if name not in parameters:
            raise HTTPException(400, f"Параметр {name} не выбран для аквариума")
        valid, error = validate_measurement_value(value, name)
        if not valid:
            raise HTTPException(400, error)
        validated_values.append((parameters[name].id, float(value)))
    # Validation finishes before any persistent object is changed or flushed.
    ids = [parameter_id for parameter_id, _ in validated_values]
    existing = (await db.execute(select(Measurement).where(
        Measurement.aquarium_id == aquarium_id, Measurement.date == measurement_date,
        Measurement.parameter_id.in_(ids),
    ))).scalars().all()
    by_parameter = {measurement.parameter_id: measurement for measurement in existing}
    for parameter_id, value in validated_values:
        if parameter_id in by_parameter:
            by_parameter[parameter_id].value = value
        else:
            db.add(Measurement(
                aquarium_id=aquarium_id, parameter_id=parameter_id,
                date=measurement_date, value=value,
            ))
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "Конфликт сохранения измерений") from exc
    return {"success": True}


@app.get("/api/aquariums/{aquarium_id}/measurements_pivot")
async def get_measurements_pivot(
    aquarium_id: int, request: Request, start_date: Optional[str] = None,
    end_date: Optional[str] = None, parameters: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    await owned_aquarium(request, db, aquarium_id)
    start, end = date_range(start_date, end_date)
    available = await selected_parameters(db, aquarium_id)
    filter_names = {name.strip() for name in parameters.split(",")} if parameters else None
    if filter_names and not filter_names.issubset({p.name for p in available}):
        raise HTTPException(400, "Фильтр содержит невыбранный параметр")
    displayed = [p for p in available if filter_names is None or p.name in filter_names]
    allowed_names = {p.name for p in displayed}
    pivot = {}
    for measurement, parameter in await measurement_rows(db, aquarium_id, start, end):
        if parameter.name not in allowed_names:
            continue
        day = measurement.date.isoformat()
        pivot.setdefault(day, {"date": day})[parameter.name] = float(measurement.value)
    for row in pivot.values():
        for parameter in displayed:
            row.setdefault(parameter.name, None)
    return {
        "data": sorted(pivot.values(), key=lambda row: row["date"]),
        "parameters": [{"name": p.name, "display_name": p.display_name, "unit": p.unit} for p in displayed],
    }


@app.get("/api/recommendations/{aquarium_id}")
async def get_recommendations_api(aquarium_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    aquarium = await owned_aquarium(request, db, aquarium_id)
    # Find the latest value of each parameter, without the former global limit 20.
    ranked = select(
        Measurement.parameter_id.label("parameter_id"), Measurement.value.label("value"),
        func.row_number().over(
            partition_by=Measurement.parameter_id,
            order_by=(desc(Measurement.date), desc(Measurement.id)),
        ).label("position"),
    ).where(Measurement.aquarium_id == aquarium_id).subquery()
    query = select(Parameter.name, ranked.c.value).join(
        ranked, ranked.c.parameter_id == Parameter.id
    ).where(ranked.c.position == 1)
    measurements = {name: float(value) for name, value in (await db.execute(query)).all()}
    recommendations = get_recommendations(aquarium.inhabitants, measurements)
    return {"recommendations": recommendations, "has_issues": bool(recommendations)}


@app.get("/api/aquariums/{aquarium_id}/export")
async def export_csv(aquarium_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    await owned_aquarium(request, db, aquarium_id)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["Дата", "Параметр", "Значение", "Единица измерения"])
    for measurement, parameter in await measurement_rows(db, aquarium_id):
        writer.writerow([
            measurement.date.isoformat(), parameter.display_name,
            float(measurement.value), parameter.unit,
        ])
    return StreamingResponse(
        iter([output.getvalue().encode("utf-8-sig")]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=aquarium_{aquarium_id}_export.csv"},
    )


@app.post("/api/profile/change-password")
async def change_password(
    request: Request, old_password: str = Form(...), new_password: str = Form(...),
    confirm_password: str = Form(...), db: AsyncSession = Depends(get_db),
):
    user = await require_user(request, db)
    if new_password != confirm_password:
        raise HTTPException(400, "Новые пароли не совпадают")
    try:
        validate_password(new_password)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not await run_in_threadpool(verify_password, old_password, user.password_hash):
        raise HTTPException(400, "Неверный текущий пароль")
    user.password_hash = await run_in_threadpool(hash_password, new_password)
    await db.commit()
    # Password changes invalidate other previously issued session cookies.
    authenticate_session(request, user)
    return {"success": True}
