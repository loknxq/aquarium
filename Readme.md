# Aquarium Monitor на Vercel

Для учебного приложения используются **Vercel Hobby** и **Neon Free**. Vercel запускает FastAPI и выдаёт адрес `*.vercel.app` с HTTPS. Neon хранит учётные записи, аквариумы и измерения в PostgreSQL. Проект рассчитан на бесплатные квоты обоих сервисов.

## Публичный стенд

[Открыть Aquarium Monitor](https://aquarium-monitor-delta.vercel.app) · [Проверить подключение к Neon](https://aquarium-monitor-delta.vercel.app/health)

## Запуск

1. **Neon.** Создайте проект на тарифе Free. Для готовой конфигурации Vercel выберите в Neon регион **AWS Europe (Frankfurt)**. Нажмите **Connect**, отключите **Connection pooling** и скопируйте строку из поля **Connection string**. Нужна строка `postgresql://…` без обрамления `psql` или кавычек. FastAPI сам создаст таблицы и справочник параметров при первом старте.
2. **GitHub.** Используйте репозиторий с исходниками приложения и настройками сборки.
3. **Vercel.** Используйте существующий проект или создайте новый проект FastAPI. Оставьте включённым **Automatically expose System Environment Variables**. Внесите две переменные в **Environment Variables** для **Production**.

| Переменная | Что указать |
| --- | --- |
| `DATABASE_URL` | Строка из Neon целиком. Приложение само переключает её на asyncpg и проверяет TLS-сертификат PostgreSQL. |
| `SECRET_KEY` | Уникальный секрет. Сгенерировать локально можно командой `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Скопируйте значение прямо в Vercel. |

Пользовательская учётная запись Vercel управляет проектом. Neon предоставляет роль с доступом к базе. При добавлении нестандартного домена укажите его в `ALLOWED_HOSTS` через запятую без схемы.

## Непрерывная интеграция и поставка

`Application CI/CD` на GitHub Actions проверяет push в `main`, `master` и ветки `release/**`, а также pull request в `main` и `master`. Две задачи выполняют один набор pytest на SQLite и PostgreSQL 15. Для PostgreSQL создаётся временный контейнер с отдельной базой. Каждая задача сохраняет свой JUnit XML. После обеих задач CI собирает целевой образ Docker `runtime`. Ручной workflow сборки позволяет при необходимости опубликовать образ в GHCR с тегом SHA.

Поставка запускается на push в `main` после успешных тестов и сборки. В **Settings → Environments** создайте `production`, разрешите развёртывание из `main` и задайте его параметры:

| Параметр | Значение |
| --- | --- |
| Переменные `VERCEL_ORG_ID`, `VERCEL_PROJECT_ID` | Идентификаторы из `.vercel/project.json` после `vercel link`. |
| Переменная `VERCEL_PRODUCTION_URL` | Публичный HTTPS-адрес проекта без завершающего слеша. |
| Секрет `VERCEL_TOKEN` | Токен учётной записи с доступом к данному проекту. |
| Секрет `VERCEL_AUTOMATION_BYPASS_SECRET` | Нужен для проверки временного URL, если в Vercel включена Deployment Protection. |

Деплой Git-интеграции отключён в `vercel.json`. GitHub Actions передаёт исходники конкретного SHA в Vercel. После сборки на Vercel workflow проверяет `/health/live` и `/health` на временном URL, назначает production-домен и повторно проверяет публичный `/health`. Закрепите задачи **Tests (sqlite)**, **Tests (postgresql)** и **Build runtime image** как обязательные проверки ветки `main`. Если проблема обнаружена после назначения домена, восстановите ранее проверенный deployment из Vercel Deployments и проверьте `/health`.

## Локальные проверки

- **Работоспособность.** Откройте `/health/live` и `/health`. Оба должны давать HTTP 200, а `/health` дополнительно возвращает `"database":"ok"`. Зарегистрируйте учебную учётную запись, создайте аквариум, добавьте измерение, проверьте историю и экспорт CSV. Убедитесь, что после повторного деплоя измерение доступно.
- **HTTPS и сессия.** Проверьте доверенный сертификат на предоставленном домене и флаги Secure, HttpOnly и SameSite у cookie `session`. Значение cookie на скриншоте закройте.
- **Брандмауэр.** В проекте Vercel откройте **Firewall → Configure → New Rule**. Для ограничения попыток входа задайте условие **Request Path Equals `/api/login`**, действие **Rate Limit**, ключ **IP**, например **20 запросов за 60 секунд** и действие при превышении **Deny**. Затем **Review Changes → Publish**. Встроенные лимиты приложения работают внутри экземпляра функции, а правило WAF действует до запуска приложения.
- **Мониторинг.** В **Observability** посмотрите вызовы, время обработки и ошибки функции. В **Logs** найдите запрос к `/health`, в Neon **Monitoring** проверьте состояние базы. Для защиты работы сохраните скриншоты из отчёта. Хост и ОС обслуживает Vercel.
- **Нагрузка.** Готовые протоколы лежат в `artifacts` и относятся к локальному стенду. Для дополнительного лёгкого замера на собственном адресе используйте `python scripts/load_test.py --base-url https://ВАШ_ПРОЕКТ.vercel.app --levels 1:15,3:30 --output artifacts/load_vercel.json`. Этот сценарий читает главную страницу и `/health`. Отмечайте, был ли первый запрос после простоя, поскольку функция и база могут стартовать с задержкой. Смешанный режим с записью используйте только на изолированной тестовой базе.

## Локальный запуск и автотесты

Из корня проекта:

```bash
python scripts/init_env.py
docker compose up -d --build
docker compose ps
```

Приложение открывается по адресу `http://localhost:8000`. Для тестов с отдельной PostgreSQL:

```bash
docker compose -f docker-compose.test.yml up --build --abort-on-container-exit --exit-code-from tests
docker compose -f docker-compose.test.yml down
```

Для тестов на изолированной SQLite установите `requirements-dev.txt` в локальное окружение Python 3.12 и запустите `python -m pytest -q` без переменных `TEST_DATABASE_URL` и `TEST_DB_NAME`. Чтобы получить развёрнутый протокол защитных проверок, выполните `python -m pytest tests/test_http_security.py tests/test_regressions.py -v`.

## Развёртывание на собственной виртуальной машине

Профиль [Ubuntu Server и Docker Compose](deploy/README.md) описывает установку ОС и зависимостей, создание пользователя, настройку портов и TLS, запуск и проверку состояния сервера. Профиль Vercel остаётся основным вариантом облачной поставки.

## Документация

- [FastAPI на Vercel](https://vercel.com/docs/frameworks/backend/fastapi)
- [Тариф Vercel Hobby](https://vercel.com/docs/plans/hobby)
- [Ограничение запросов в Vercel WAF](https://vercel.com/docs/vercel-firewall/vercel-waf/rate-limiting)
- [Тарифы Neon](https://neon.com/pricing)
- [Подключение к Neon](https://neon.com/docs/connect/connect-from-any-app)
- [Подготовка релиза Vercel без назначения домена](https://vercel.com/docs/cli/deploy#skip-domain)
- [Назначение production-домена](https://vercel.com/docs/cli/promote)
