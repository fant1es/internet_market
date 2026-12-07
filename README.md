# Интернет-магазин

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white) ![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)  ![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)  ![Docker](https://img.shields.io/badge/Docker-compose-2496ED?logo=docker&logoColor=white)  ![Tests](https://img.shields.io/badge/tests-pytest-0A9EDC?logo=pytest&logoColor=white)

---

## О проекте

Данный проект является учебным курсовым full-stack проектом по реализации интернет магазина с полным циклом обработки заказа.
Полным циклом покупки для пользователя является: регистрация, посещение каталога, добавление товаров в корзину, оформление заказа, получения чека на почту.

## Возможности

- Регистрация и авторизация с определением ролей `user` / `admin`;
- Фильтр по категории, сортировка, пагинация, живой поиск с debounce в каталоге;
- Добавление товаров, изменение их количества, удаление, подсчёт суммы внутри корзины;
- Оформление заказа в одной транзакции (блокировка строк, снапшот цен, списание остатков, откат при нехватке товара);
- История заказов со статусами: `pending` / `paid` / `completed` / `cancelled`;
- Панель администратора с CRUD товаров, мягким удалением и загрузкой изображений;
- Генерация PDF-чека и отправка на email, печать чека из браузера;
- Экспорт заказов в Excel;
- Логирование ключевых событий;
- Локализация интерфейса RU / EN.

## Технологии

| Область        | Инструменты                                                           |
| -------------- | --------------------------------------------------------------------- |
| Backend        | FastAPI (async), SQLAlchemy 2.0, Alembic, Pydantic, pydantic-settings |
| База данных    | PostgreSQL (драйвер `asyncpg`)                                        |
| Frontend       | Jinja2, vanilla JS (`fetch`, JSON), Bootstrap / Tailwind              |
| Документы      | WeasyPrint (PDF), openpyxl (Excel)                                    |
| Безопасность   | passlib / bcrypt, сессии (cookie) или JWT                             |
| Инфраструктура | Docker, Docker Compose                                                |
| Тесты          | pytest                                                                |

## Быстрый старт

Для установки и работы проекта нужен установленный [Docker](https://docs.docker.com/get-docker/) с Docker Compose.

```bash
git clone <URL-репозитория>
cd <папка-проекта>

cp .env.example .env        
docker compose up --build
```

Затем выполните миграции и заполните базу данных тестовыми данными **(один раз после первого запуска)** следующими командами:

```bash
docker compose exec web alembic upgrade head
docker compose exec web python scripts/seed_db.py
```

После запуска для проверки работы веб-приложения опробуйте несколько страниц:

| Адрес                       | Что там                                                                                                                                                                                                                                       |
| --------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| http://localhost:8000       | Магазин                                                                                                                                                                                                                                       |
| http://localhost:8000/docs  | Swagger UI (документация API)                                                                                                                                                                                                                 |
| http://localhost:8000/admin | Панель администратора                                                                                                                                                                                                                         |
| http://localhost:8025       | Mailpit — перехват писем в разработке (если подключён, см. [Troubleshooting](https://claude.ai/chat/49d8ce4c-a9c5-4259-a553-b022567b3b3f#%D0%BF%D0%B8%D1%81%D1%8C%D0%BC%D0%B0-%D0%BD%D0%B5-%D0%BF%D1%80%D0%B8%D1%85%D0%BE%D0%B4%D1%8F%D1%82)) |

## Демо-доступ

После выполнения `scripts/seed_db.py` в базе доступны тестовые аккаунты:

| Роль          | Email               | Пароль       | Что можно                              |
| ------------- | ------------------- | ------------ | -------------------------------------- |
| Администратор | `admin@example.com` | `admin12345` | Админка, CRUD товаров, экспорт заказов |
| Покупатель    | `user@example.com`  | `user12345`  | Каталог, корзина, оформление заказов   |

Также данный скрипт создает следующие данные:

- 3–5 категорий и 15–20 товаров с ценами и остатками;
- пустую корзину для каждого тестового пользователя;
- один товар с остатком `1` — удобно проверять сценарий «товара не хватает» (ответ `409`).
## Скрипты и команды

### Скрипты в `scripts/`

|Скрипт|Назначение|Пример запуска|
|---|---|---|
|`seed_db.py`|Наполняет БД категориями, товарами и демо-пользователями. Повторный запуск не создаёт дубликаты (проверка по `sku` и `email`).|`docker compose exec web python scripts/seed_db.py`|
|`seed_db.py --reset`|Очищает таблицы и создаёт данные заново. **Удаляет все данные.**|`docker compose exec web python scripts/seed_db.py --reset`|
|`create_admin.py`|Создаёт администратора с указанными данными или повышает существующего пользователя.|`docker compose exec web python scripts/create_admin.py --email you@example.com --password '...'`|

### Частые команды

```bash
# запуск и остановка
docker compose up --build         # собрать и запустить
docker compose up -d              # запуск в фоне
docker compose down               # остановить
docker compose down -v            # остановить и удалить данные БД

# логи
docker compose logs -f web        # логи приложения
docker compose logs -f db         # логи PostgreSQL

# миграции
docker compose exec web alembic upgrade head
docker compose exec web alembic downgrade -1
docker compose exec web alembic revision --autogenerate -m "описание"

# тесты
docker compose exec web pytest
docker compose exec web pytest tests/test_auth.py -v

# оболочки
docker compose exec web bash
docker compose exec db psql -U $POSTGRES_USER -d $POSTGRES_DB
```

## Структура проекта

```
├── app/
│   ├── main.py
│   ├── config.py              # настройки из переменных окружения
│   ├── database.py            # async engine, сессии, get_db()
│   ├── i18n.py                # локализация RU / EN
│   ├── logging_setup.py       # настройка логирования
│   ├── middleware.py          # определение языка и т.п.
│   ├── utils/                 # вспомогательные функции
│   ├── dependencies/          # get_current_user, get_current_admin
│   ├── models/                # SQLAlchemy-модели
│   ├── schemas/               # Pydantic-схемы
│   ├── routers/               # эндпоинты (auth, products, cart, orders, admin)
│   ├── services/              # order_service, receipt_service, email_service
│   ├── scripts/               # seed_db.py, create_admin.py
│   ├── locales/               # переводы (en/, ru/)
│   ├── templates/             # Jinja2-шаблоны (страницы, admin/, auth/, emails/)
│   └── static/
│       ├── css/
│       ├── js/
│       └── img/               # изображения, в т.ч. products/ — загруженные товары
├── alembic/                   # миграции (versions/, env.py)
├── tests/
├── logs/
├── .env.example               # шаблон переменных окружения
├── .env.docker                # переменные окружения для Docker
├── docker-compose.yml
├── Dockerfile
├── README.md
└── requirements.txt
```

## Модель данных

`User` · `Category` · `Product` · `Cart` · `CartItem` · `Order` · `OrderItem`

Ключевые ограничения: уникальные `users.email` и `products.sku`, составной уникальный индекс `cart_items (cart_id, product_id)`. В `order_items` сохраняется снэпшот названия и цены товара на момент заказа.

## API

Все эндпоинты принимают и возвращают JSON. Исключение — загрузка изображения товара (`multipart/form-data`). Актуальная интерактивная документация — в Swagger UI (`/docs`).

|Метод|Путь|Описание|Доступ|
|---|---|---|---|
|POST|`/auth/register`|Регистрация (создаёт пользователя и пустую корзину)|все|
|POST|`/auth/login`|Вход|все|
|GET|`/products`|Список товаров (фильтр, поиск, пагинация)|все|
|GET|`/products/{id}`|Карточка товара|все|
|GET|`/cart`|Содержимое корзины и сумма|user|
|POST|`/cart/items`|Добавить товар|user|
|PATCH|`/cart/items/{id}`|Изменить количество|user|
|DELETE|`/cart/items/{id}`|Удалить позицию|user|
|POST|`/orders`|Оформить заказ (`409`, если товара не хватает)|user|
|GET|`/orders`|История заказов|user|
|POST / PUT / PATCH|`/admin/products`|Управление товарами, скрыть / показать|admin|
|GET|`/admin/orders/export`|Выгрузка заказов в `.xlsx`|admin|
## Тесты
```bash
docker compose exec web pytest
```

Покрыто: регистрация и вход, корзина, успешное оформление заказа, гонка за последний товар, откат при нехватке остатка.

## Troubleshooting

Если что-то не работает, сначала посмотрите логи: `docker compose logs -f web`.

### Порт уже занят

**Симптом:** `Bind for 0.0.0.0:5432 failed: port is already allocated` или то же для `8000`.

**Причина:** на машине уже запущен локальный PostgreSQL или другое приложение на этом порту.

**Решение:** либо остановите то, что занимает порт, либо поменяйте внешний порт в `docker-compose.yml` (внутренний остаётся прежним):

```yaml
services:
  db:
    ports:
      - "5433:5432"   # снаружи 5433, внутри контейнера 5432
  web:
    ports:
      - "8001:8000"
```

Контейнер `web` обращается к БД по имени сервиса `db:5432`, поэтому `DATABASE_URL` менять не нужно. Менять его нужно только при подключении к БД с хоста (например, из DBeaver) — тогда используйте порт `5433`.

Узнать, кто занял порт: `lsof -i :5432` (Linux/macOS) или `netstat -ano | findstr :5432` (Windows).

### База данных не успела подняться

**Симптом:** при старте `web` падает с `ConnectionRefusedError`, `connection refused` или `the database system is starting up`, а при повторном запуске всё работает.

**Причина:** `depends_on` без условия ждёт только запуска контейнера `db`, а не готовности PostgreSQL принимать подключения.

**Решение:** добавьте healthcheck и дождитесь его:

```yaml
services:
  db:
    image: postgres:16
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U $${POSTGRES_USER} -d $${POSTGRES_DB}"]
      interval: 5s
      timeout: 5s
      retries: 10

  web:
    depends_on:
      db:
        condition: service_healthy
```

### WeasyPrint не находит системные библиотеки

**Симптом:** при генерации чека ошибка вида `OSError: cannot load library 'libpango-1.0-0'` или `libgobject-2.0-0`.

**Причина:** WeasyPrint зависит от системных библиотек (Pango, HarfBuzz), которых нет в `python:*-slim` образах.

**Решение:** установите их в `Dockerfile` (для образов на базе Debian):

```dockerfile
RUN apt-get update && apt-get install -y --no-install-recommends \
        libpango-1.0-0 \
        libpangoft2-1.0-0 \
        libharfbuzz-subset0 \
        fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
```

`fonts-dejavu-core` нужен, чтобы кириллица в PDF отображалась корректно, а не квадратами. После изменения пересоберите образ: `docker compose build --no-cache web`.

### Письма не приходят

**Симптом:** заказ оплачен, но письмо с чеком не отправляется; в логах `SMTPAuthenticationError`, `Connection refused` или `timed out`.

**Что проверить:**

1. **Переменные SMTP** в `.env` заполнены, и контейнер перезапущен после их изменения (`docker compose up -d --force-recreate web`).
2. **Порт и шифрование:** `587` обычно требует STARTTLS, `465` — SSL. Несоответствие даёт таймаут или ошибку рукопожатия.
3. **Gmail и аналоги:** обычный пароль от аккаунта не подходит, нужен пароль приложения (app password) при включённой двухфакторной аутентификации.
4. **Сеть:** некоторые провайдеры и облачные хостинги блокируют исходящий порт 25.
5. **Спам:** письмо могло уйти, но попасть в папку «Спам».

**Для разработки** удобнее не использовать реальный SMTP, а поднять локальный перехватчик писем [Mailpit](https://github.com/axllent/mailpit):

```yaml
services:
  mailpit:
    image: axllent/mailpit
    ports:
      - "8025:8025"   # веб-интерфейс
      - "1025:1025"   # SMTP
```

```env
SMTP_HOST=mailpit
SMTP_PORT=1025
SMTP_USER=
SMTP_PASSWORD=
```

Все отправленные письма появятся на http://localhost:8025.

### `relation "users" does not exist`

Миграции не применены. Выполните `docker compose exec web alembic upgrade head`.

### Загруженные изображения пропадают после перезапуска

Файлы сохраняются внутри контейнера и исчезают при его пересоздании. Примонтируйте папку как volume:

```yaml
web:
  volumes:
    - ./app/static/img/products:/app/app/static/img/products
```

### Полный сброс окружения

Если ничего не помогает и данные не жалко:

```bash
docker compose down -v
docker compose up --build
docker compose exec web alembic upgrade head
docker compose exec web python scripts/seed_db.py
```
