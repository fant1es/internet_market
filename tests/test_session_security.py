import base64
import json
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from jose import jwt
from sqlalchemy import update

from app.config import settings
from app.models import User


PASSWORD = "Secret123"
USER_EMAIL = "user@example.com"
PROTECTED = ["/auth/me", "/cart"]


# region --- Помощники --------------------------------------------------------------
def make_token(user_id, tv: int = 0, *, secret: str | None = None, algorithm: str | None = None,
               expires_in: timedelta = timedelta(minutes=5), drop: tuple[str, ...] = (), **overrides) -> str:
    """Токен, подписанный по-настоящему (по умолчанию корректный). Любой claim можно переопределить или убрать."""
    claims = {"sub": str(user_id), "tv": tv, "exp": datetime.now(timezone.utc) + expires_in, **overrides}
    for name in drop:
        claims.pop(name)
    return jwt.encode(claims, secret or settings.secret_key, algorithm=algorithm or settings.algorithm)


def _b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).rstrip(b"=").decode()


def unsigned_token(user_id) -> str:
    """Токен с alg=none: без подписи вообще."""
    header = {"alg": "none", "typ": "JWT"}
    claims = {"sub": str(user_id), "tv": 0, "exp": int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp())}
    return f"{_b64(header)}.{_b64(claims)}."


def tamper_sub(token: str, new_sub) -> str:
    """Подменяет sub в payload, оставляя старую подпись."""
    header, payload, signature = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    claims["sub"] = str(new_sub)
    return f"{header}.{_b64(claims)}.{signature}"


OTHER_ALGORITHM = "HS512" if settings.algorithm != "HS512" else "HS256"


def bad_tokens(user_id: int, other_id: int) -> dict[str, str]:
    return {
        "empty": "",
        "garbage": "not-a-jwt",
        "expired": make_token(user_id, expires_in=timedelta(minutes=-1)),
        "wrong_secret": make_token(user_id, secret="not-the-real-secret"),
        "other_algorithm": make_token(user_id, secret=settings.secret_key, algorithm=OTHER_ALGORITHM),
        "alg_none": unsigned_token(user_id),
        "tampered_sub": tamper_sub(make_token(user_id), other_id),
        "no_sub": make_token(user_id, drop=("sub",)),
        "sub_not_number": make_token(user_id, sub="abc"),
        "sub_float": make_token(user_id, sub="1.5"),
        "unknown_user": make_token(999999),
        "stale_tv": make_token(user_id, tv=999),
    }


CASES = list(bad_tokens(1, 2))


@pytest_asyncio.fixture(scope="function")
async def users(user_client, other_user_client) -> tuple[int, int]:
    """id двух обычных пользователей: жертва и «чужой»."""
    me = (await user_client.get("/auth/me")).json()["id"]
    other = (await other_user_client.get("/auth/me")).json()["id"]
    return me, other


async def set_user_fields(db_session, **values):
    await db_session.execute(update(User).where(User.email == USER_EMAIL).values(**values))
    await db_session.commit()
# endregion


# region --- Контроль: помощники работают -------------------------------------------
async def test_forged_valid_token_is_accepted(client, users):
    """Без этого теста все негативные ниже ничего бы не доказывали: токен, собранный здесь, обязан работать."""
    client.cookies.set("access_token", make_token(users[0]))

    response = await client.get("/auth/me")

    assert response.status_code == 200
    assert response.json()["email"] == USER_EMAIL
# endregion


# region --- Плохие токены ----------------------------------------------------------
@pytest.mark.parametrize("path", PROTECTED)
@pytest.mark.parametrize("case", CASES)
async def test_bad_token_is_rejected(client, users, case, path):
    client.cookies.set("access_token", bad_tokens(*users)[case])

    response = await client.get(path)

    assert response.status_code == 401


async def test_tampered_token_does_not_expose_other_user(client, users):
    """Подмена sub на чужой id не даёт увидеть чужой профиль."""
    client.cookies.set("access_token", bad_tokens(*users)["tampered_sub"])

    response = await client.get("/auth/me")

    assert response.status_code == 401
    assert "other@example.com" not in response.text


async def test_authorization_header_is_not_a_session(client, users):
    """Сессия живёт только в cookie: токен в заголовке Authorization не авторизует."""
    response = await client.get("/auth/me", headers={"Authorization": f"Bearer {make_token(users[0])}"})

    assert response.status_code == 401
# endregion


# region --- Версия токена (tv) и блокировка ----------------------------------------
async def test_token_without_tv_is_treated_as_version_zero(client, users):
    """Токены, выданные до появления tv, продолжают работать, пока версия пользователя 0."""
    client.cookies.set("access_token", make_token(users[0], drop=("tv",)))

    assert (await client.get("/auth/me")).status_code == 200


async def test_token_without_tv_dies_after_version_bump(client, db_session, users):
    await set_user_fields(db_session, token_version=1)
    client.cookies.set("access_token", make_token(users[0], drop=("tv",)))

    assert (await client.get("/auth/me")).status_code == 401


async def test_version_bump_kills_existing_sessions(user_client, db_session):
    """Смена пароля или почты увеличивает token_version: уже выданные сессии перестают работать."""
    assert (await user_client.get("/auth/me")).status_code == 200

    await set_user_fields(db_session, token_version=User.token_version + 1)

    assert (await user_client.get("/auth/me")).status_code == 401
    assert (await user_client.get("/cart")).status_code == 401


async def test_relogin_after_version_bump_works(user_client, client, db_session):
    await set_user_fields(db_session, token_version=User.token_version + 1)

    login = await client.post("/auth/login", json={"email": USER_EMAIL, "password": PASSWORD})

    assert login.status_code == 200
    assert (await client.get("/auth/me")).status_code == 200


async def test_blocked_user_loses_access(user_client, db_session):
    assert (await user_client.get("/auth/me")).status_code == 200

    await set_user_fields(db_session, is_active=False)

    assert (await user_client.get("/auth/me")).status_code == 401
    assert (await user_client.get("/cart")).status_code == 401


async def test_blocked_user_cannot_log_in(client, user_client, db_session):
    await set_user_fields(db_session, is_active=False)

    response = await client.post("/auth/login", json={"email": USER_EMAIL, "password": PASSWORD})

    assert response.status_code in (401, 403)
    assert "access_token" not in response.cookies
# endregion


# region --- Токен, который выдаёт логин --------------------------------------------
async def test_login_cookie_flags(client, user_client):
    response = await client.post("/auth/login", json={"email": USER_EMAIL, "password": PASSWORD})

    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie       # JS не читает токен, значит, XSS его не украдёт
    assert "samesite=" in cookie      # защита от CSRF


async def test_login_token_claims(client, user_client):
    """В токене только sub, tv и exp: ни почты, ни роли, ни хэша пароля."""
    response = await client.post("/auth/login", json={"email": USER_EMAIL, "password": PASSWORD})

    claims = jwt.get_unverified_claims(response.cookies["access_token"])

    assert set(claims) == {"sub", "tv", "exp"}


async def test_login_token_lifetime(client, user_client):
    response = await client.post("/auth/login", json={"email": USER_EMAIL, "password": PASSWORD})

    claims = jwt.get_unverified_claims(response.cookies["access_token"])
    lifetime = claims["exp"] - datetime.now(timezone.utc).timestamp()

    expected = settings.access_token_expire_minutes * 60
    assert expected - 60 <= lifetime <= expected + 5
# endregion


# region --- HTML-страницы с плохим токеном -----------------------------------------
# Страницы используют «необязательного» пользователя: испорченная cookie = гость, а не ошибка 500.

@pytest.mark.parametrize("case", ["garbage", "expired", "wrong_secret", "stale_tv"])
async def test_pages_treat_bad_token_as_guest(client, users, case):
    client.cookies.set("access_token", bad_tokens(*users)[case])

    login_page = await client.get("/login")
    cart_page = await client.get("/my-cart")
    admin_page = await client.get("/admin")

    assert login_page.status_code == 200             # гостю показывается форма входа
    assert cart_page.is_redirect and cart_page.headers["location"] == "/login"
    assert admin_page.is_redirect and admin_page.headers["location"] == "/login"


@pytest.mark.parametrize("path", ["/login", "/register"])
async def test_logged_in_user_is_redirected_from_auth_pages(user_client, path):
    response = await user_client.get(path)

    assert response.is_redirect
    assert response.headers["location"] == "/"


async def test_confirm_email_page_does_not_leak_token_in_referrer(client):
    """Токен подтверждения лежит в URL: страница запрещает отдавать его в Referer."""
    response = await client.get("/confirm-email")

    assert response.headers["referrer-policy"] == "no-referrer"
# endregion