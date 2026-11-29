# Развёртывание Aquarium Monitor на Ubuntu Server

Профиль рассчитан на Ubuntu Server 24.04 LTS с публичным IP и DNS-именем. Для учебного стенда начальная конфигурация составляет 2 vCPU, 2 ГБ ОЗУ и 20 ГБ диска. Объём диска уточняют по данным и резервным копиям. Docker Compose запускает FastAPI, PostgreSQL и Caddy. Публичный трафик принимает Caddy. Порт приложения доступен на loopback, порт PostgreSQL доступен внутри сети Compose.

## ОС и права

Установите Ubuntu Server либо создайте виртуальную машину из официального облачного образа. Через учётную запись администратора выполните:

```bash
sudo apt update
sudo apt upgrade -y
sudo apt install -y openssh-server ufw unattended-upgrades python3 ca-certificates curl cron
sudo systemctl enable --now cron
sudo systemctl enable --now apt-daily-upgrade.timer
sudo adduser --disabled-password --gecos "" aquarium-deploy
sudo install -d -m 0750 -o aquarium-deploy -g aquarium-deploy /opt/aquarium-monitor
```

Для пользователя `aquarium-deploy` установите публичный SSH-ключ в `~/.ssh/authorized_keys` с правами `0600` и каталогом `.ssh` с правами `0700`. Этот пользователь загружает файлы проекта по SSH. Команды Docker выполняет администратор через `sudo`. В контейнере FastAPI используется непривилегированный UID 10001, файловая система приложения доступна только для чтения, capabilities сброшены.

Установите Docker Engine и Compose Plugin из [официального репозитория Docker для Ubuntu](https://docs.docker.com/engine/install/ubuntu/#install-using-the-apt-repository) и включите `sudo systemctl enable --now docker`. Проверьте доступ по SSH с ключом во второй сессии, затем ограничьте SSH одним административным IP. В первой команде замените учебный IP реальным.

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow from 203.0.113.10 to any port 22 proto tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
sudo ufw status verbose
```

Продублируйте правила входящего доступа в сетевом брандмауэре провайдера. У Docker собственные правила для опубликованных портов, поэтому внешняя фильтрация и привязка портов в Compose важны. Проверьте A/AAAA-записи домена. При отсутствии маршрута IPv6 используйте только A-запись.

## Запуск приложения

Загрузите проверенную версию исходников в `/opt/aquarium-monitor`. Сгенерируйте секреты и ограничьте доступ к файлу настроек.

```bash
cd /opt/aquarium-monitor
umask 077
python3 scripts/init_env.py
chmod 600 .env
```

Добавьте в `.env` строки `AQUARIUM_DOMAIN=aquarium.example.org` и `ACME_EMAIL=ops@example.org` со своими значениями. Укажите `ALLOWED_HOSTS=localhost,127.0.0.1,aquarium.example.org` с тем же доменом. Затем запустите стек:

```bash
sudo docker compose -f docker-compose.yml -f docker-compose.vm.yml config --quiet
sudo docker compose -f docker-compose.yml -f docker-compose.vm.yml up -d --build --wait
sudo docker compose -f docker-compose.yml -f docker-compose.vm.yml ps
curl --fail --show-error https://aquarium.example.org/health/live
curl --fail --show-error https://aquarium.example.org/health
```

Caddy запрашивает и обновляет сертификат автоматически. DNS и доступ по портам 80/443 должны быть готовы до пуска. Веб-приложение доверяет forwarded-заголовкам только от адреса Caddy в выделенной сети и включает Secure для сессионной cookie. При конфликте подсетей поменяйте подсеть, диапазон динамических адресов и фиксированный адрес в `docker-compose.vm.yml` вместе со значением `--forwarded-allow-ips`. Фиксированный адрес Caddy должен оставаться вне динамического диапазона. Данные PostgreSQL и сертификаты сохраняются в именованных томах.

## Мониторинг и проверка выпуска

Включите внешнюю HTTPS-проверку `/health` с уведомлением при 5xx или тайм-ауте. Для контроля с хоста добавьте от имени `aquarium-deploy` через `crontab -e` локальную проверку каждые пять минут. Установите доставку сообщений cron, если она требуется для уведомлений:

```cron
*/5 * * * * /usr/bin/python3 /opt/aquarium-monitor/scripts/check_health.py --disk /opt/aquarium-monitor --timeout 20 --url https://aquarium.example.org/health >> /home/aquarium-deploy/aquarium-health.log 2>&1
```

Журнал Compose доступен через `sudo docker compose -f docker-compose.yml -f docker-compose.vm.yml logs --tail=100 web caddy db`. Ограничение размера журналов Docker задано в конфигурации. Файл локальной проверки можно включить в logrotate. Для резервного копирования PostgreSQL используйте `sudo bash scripts/backup_db.sh` из каталога проекта и храните копию отдельно от VM. Периодически проверяйте восстановление на отдельной базе.

Для подтверждения установки сохраните версии Ubuntu и Docker, права каталога, вывод `ufw status`, `compose ps`, ответ HTTPS и результат `check_health.py`. Проверьте в браузере регистрацию, сессию, сохранение замера и чтение после перезапуска контейнера. Используйте отдельную тестовую базу для проверки отказа.

Документация. [Брандмауэр Ubuntu](https://documentation.ubuntu.com/server/how-to/security/firewalls/), [публикация портов Docker](https://docs.docker.com/engine/network/packet-filtering-firewalls/), [автоматический HTTPS Caddy](https://caddyserver.com/docs/automatic-https).
