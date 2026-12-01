from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.staticfiles import StaticFiles

from app.routers import pages, products, brands, categories, carts, balance, orders, admin_reports, admin_attributes, \
    langs
from app.routers import admin_references, admin_products
from app.routers import reviews
from app.routers.auth import auth_router
from app.routers import users
from app.logging_setup import setup_logging
from app.middleware import request_id_middleware, lang_middleware
from app.utils.errors import AppError, app_error_handler, validation_error_handler

app = FastAPI()
app.include_router(auth_router)
app.include_router(pages.router)
app.include_router(products.router)
app.include_router(categories.router)
app.include_router(brands.router)
app.include_router(admin_products.router)
app.include_router(admin_references.brands_admin)
app.include_router(admin_references.categories_admin)
app.include_router(carts.router)
app.include_router(balance.router)
app.include_router(orders.router)
app.include_router(users.router)
app.include_router(admin_reports.router)
app.include_router(admin_attributes.router)
app.include_router(reviews.review_router)
app.include_router(reviews.product_reviews_router)
app.include_router(langs.router)
app.mount("/static", StaticFiles(directory="app/static"), name="static")

setup_logging()

app.middleware("http")(request_id_middleware)
app.middleware("http")(lang_middleware)

app.add_exception_handler(AppError, app_error_handler)
app.add_exception_handler(RequestValidationError, validation_error_handler)

@app.get("/health")
def health():
    return {"status": "ok"}