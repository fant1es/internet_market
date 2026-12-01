from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import Response

from app.database import get_db
from app.dependencies.auth import CurrentUser
from app.i18n import DEFAULT, translate
from app.schemas.auth import LoginSchema, RegisterSchema, UserOut, ConfirmEmailSchema
from app.services import user_service
from app.utils.auth_cookie import set_auth_cookie

auth_router = APIRouter(prefix="/auth", tags=["auth"])


@auth_router.post("/register", response_model=UserOut)
async def register(data: RegisterSchema, db: Annotated[AsyncSession, Depends(get_db)]):
    return await user_service.register_user(db, data.name, data.email, data.password)


@auth_router.post("/login", response_model=UserOut)
async def login(data: LoginSchema, db: Annotated[AsyncSession, Depends(get_db)], response: Response):
    user = await user_service.authenticate(db, data.email, data.password)
    set_auth_cookie(response, user)
    return user


@auth_router.get("/me", response_model=UserOut)
async def get_me(user: CurrentUser):
    return user


@auth_router.post("/logout")
async def logout(request: Request, response: Response):
    response.delete_cookie(key="access_token")
    lang = getattr(request.state, "lang", DEFAULT)
    return {"detail": translate("msg.logged_out", lang)}


@auth_router.post("/confirm-email")
async def confirm_email(data: ConfirmEmailSchema, db: Annotated[AsyncSession, Depends(get_db)],
                        request: Request, response: Response):
    # Об успехе пишет сам сервис (audit)
    await user_service.confirm_email_change(db, data.token)

    # Удаляем куки, т.к. после подтверждения сессия будет убита
    response.delete_cookie(key="access_token")
    lang = getattr(request.state, "lang", DEFAULT)
    return {"detail": translate("msg.email_changed", lang)}