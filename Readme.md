# Aquarium Monitor на Vercel

Для учебного приложения используются **Vercel Hobby** и **Neon Free**. Vercel запускает FastAPI и выдаёт адрес `*.vercel.app` с HTTPS. Neon хранит учётные записи, аквариумы и измерения в PostgreSQL. Проект рассчитан на бесплатные квоты обоих сервисов.

## Публичный стенд

[Открыть Aquarium Monitor](https://aquarium-monitor-delta.vercel.app) · [Проверить подключение к Neon](https://aquarium-monitor-delta.vercel.app/health)

Рабочий стенд опубликован через Vercel CLI. Для обновления из корня репозитория один раз привяжите папку командой `npx vercel link --project aquarium-monitor`, затем запустите `npx vercel deploy --prod`. Пуш в `main` сам по себе не запускает этот деплой.

## Развёртывание нового проекта

1. **Neon.** Создайте проект на тарифе Free. Для готовой конфигурации Vercel выберите в Neon регион **AWS Europe (Frankfurt)**. Нажмите **Connect**, отключите **Connection pooling** и скопируйте строку из поля **Connection string**. Нужна строка `postgresql://…` без обрамления `psql` или кавычек. FastAPI сам создаст таблицы и справочник параметров при первом старте. 
2. **GitHub.** Распакуйте архив и загрузите исходники из папки `aquarium_monitor` в корень собственного репозитория. Подойдёт личный приватный репозиторий. Файлы `.python-version`, `.gitignore` и `.vercelignore` тоже нужны. Папки `artifacts` и `reports` нужны для отчёта и могут остаться на компьютере. Секреты в GitHub не загружайте.
3. **Vercel.** В аккаунте Hobby выберите **Add New → Project** и импортируйте репозиторий. Выберите **FastAPI**, если фреймворк не определился автоматически. Оставьте стандартные поля сборки и включённый параметр **Automatically expose System Environment Variables**. Перед **Deploy** внесите две переменные в **Environment Variables** для **Production**.

| Переменная | Что указать |
| --- | --- |
| `DATABASE_URL` | Строка из Neon целиком. Приложение само переключает её на asyncpg и проверяет TLS-сертификат PostgreSQL. |
| `SECRET_KEY` | Уникальный секрет. Сгенерировать локально можно командой `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Скопируйте значение прямо в Vercel. |

После **Deploy** откройте ссылку из **Production → Domains**, например `https://имя-проекта.vercel.app`. Пользовательская учётная запись Vercel управляет проектом. Neon предоставляет роль с доступом к базе этого проекта. Переменные привязаны к Production. Для отдельного Preview при необходимости используйте другую базу и ключ. При добавлении нестандартного домена укажите его в `ALLOWED_HOSTS` через запятую без схемы и повторите деплой.

## Проверки для отчёта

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

## Что покрывает задание

Vercel подходит, если в задании принимается управляемая платформа. Вы настраиваете проект, зависимости, переменные, HTTPS, WAF и мониторинг приложения. Операционную систему, системные учётные записи Linux, обновления хоста и его сетевые порты обслуживают провайдеры. Если нужно показать ручную настройку ОС и создание пользователя Linux, это делается на виртуальной машине.

## Документация

- [FastAPI на Vercel](https://vercel.com/docs/frameworks/backend/fastapi)
- [Тариф Vercel Hobby](https://vercel.com/docs/plans/hobby)
- [Ограничение запросов в Vercel WAF](https://vercel.com/docs/vercel-firewall/vercel-waf/rate-limiting)
- [Тарифы Neon](https://neon.com/pricing)
- [Подключение к Neon](https://neon.com/docs/connect/connect-from-any-app)
