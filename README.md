# TechRegulation Monitor

Flask-приложение для мониторинга официальных материалов о правовом регулировании искусственного интеллекта.

## Структура проекта

```text
.
├─ app.py                 # Flask-приложение, API, авторизация, история обновлений
├─ scraper.py             # источники, парсинг, фильтрация, NLP-классификация
├─ run_server.py          # локальный запуск
├─ requirements.txt       # зависимости Python
├─ Procfile               # запуск на хостинге
├─ templates/             # HTML-шаблоны
├─ static/                # статические файлы
├─ data/                  # локальные данные и секреты, не коммитятся
├─ docs/                  # устав, отчеты, инструкции, скриншоты
├─ quality_assurance/     # тесты, QA-отчеты, инструменты проверки
└─ scripts/               # вспомогательные скрипты
```

## Важные файлы

- `data/cache.json` - текущий кэш найденных материалов.
- `data/users.json` - локальные учетные записи.
- `data/email_config.json` - настройки email-рассылки без пароля SMTP.
- `data/update_history/` - история обновлений и Excel-отчеты.
- `docs/Устав проекта AI Regulation Monitor.docx` - актуальный устав проекта.
- `quality_assurance/tests/` - автоматические тесты качества и безопасности.
- `quality_assurance/tools/smtp_test.py` - тест отправки письма через SMTP.

## Запуск

```bash
python run_server.py
```

## Тесты

```bash
python -m unittest discover -s quality_assurance\tests -v
```

## Примечания по безопасности

Файлы `.env`, `data/users.json`, `data/email_config.json`, `data/.ai_monitor_secret`, `data/secrets/`, `data/cache.json` и `data/update_history/` не должны попадать в GitHub. Они уже добавлены в `.gitignore`.

## Развертывание на Ubuntu VPS

Подготовленные файлы для сервера находятся в `deploy/`. Ниже приведён рабочий порядок для одного VPS с Nginx, Waitress и Yandex SMTP. На одном наборе данных должен работать только **один** экземпляр приложения: он же выполняет еженедельный сбор и отправляет письма.

1. На сервере установите системные пакеты и создайте служебного пользователя:

   ```bash
   sudo apt update
   sudo apt install -y python3 python3-venv python3-pip nginx certbot python3-certbot-nginx git
   sudo useradd --system --create-home --shell /usr/sbin/nologin ai-monitor
   sudo install -d -o ai-monitor -g ai-monitor -m 700 /var/lib/ai-regulation-monitor
   ```

2. Загрузите исходный код в `/opt/ai-regulation-monitor` через Git или SFTP. Не загружайте локальные `.env`, `data/`, `private_credentials.txt` и Word-документы. Затем создайте виртуальное окружение:

   ```bash
   sudo git clone https://github.com/probab1ly/mgua_project1_parsing.git /opt/ai-regulation-monitor
   sudo chown -R ai-monitor:ai-monitor /opt/ai-regulation-monitor
   sudo -u ai-monitor python3 -m venv /opt/ai-regulation-monitor/.venv
   sudo -u ai-monitor /opt/ai-regulation-monitor/.venv/bin/pip install --upgrade pip
   sudo -u ai-monitor /opt/ai-regulation-monitor/.venv/bin/pip install -r /opt/ai-regulation-monitor/requirements.txt
   ```

3. Создайте постоянный файл настроек вне репозитория. Секретный ключ генерируется одной командой. В `AI_MONITOR_EMAIL_RECIPIENTS` перечислите получателей через запятую, а в `AI_MONITOR_SMTP_PASSWORD` укажите пароль приложения Yandex, не пароль почтового ящика:

   ```bash
   sudo cp /opt/ai-regulation-monitor/.env.example /etc/ai-regulation-monitor.env
   sudo nano /etc/ai-regulation-monitor.env
   openssl rand -base64 48
   sudo chown root:ai-monitor /etc/ai-regulation-monitor.env
   sudo chmod 640 /etc/ai-regulation-monitor.env
   ```

4. Создайте первую учётную запись с явной ролью администратора. Пароль вводится скрыто и в Git не попадает:

   ```bash
   sudo -u ai-monitor /opt/ai-regulation-monitor/.venv/bin/python /opt/ai-regulation-monitor/scripts/admin/create_user.py admin --role admin --file /var/lib/ai-regulation-monitor/users.json
   ```

   Если переносите существующий `users.json` по защищённому каналу, один раз назначьте администратора командой:

   ```bash
   sudo -u ai-monitor /opt/ai-regulation-monitor/.venv/bin/python /opt/ai-regulation-monitor/scripts/admin/migrate_users.py --admin ИМЯ_АДМИНИСТРАТОРА --file /var/lib/ai-regulation-monitor/users.json
   ```

5. Установите сервис и обратный прокси. В Nginx замените `example.org` на свой домен, затем получите сертификат:

   ```bash
   sudo cp /opt/ai-regulation-monitor/deploy/ai-regulation-monitor.service /etc/systemd/system/
   sudo cp /opt/ai-regulation-monitor/deploy/nginx-ai-regulation-monitor.conf /etc/nginx/sites-available/ai-regulation-monitor
   sudo ln -s /etc/nginx/sites-available/ai-regulation-monitor /etc/nginx/sites-enabled/ai-regulation-monitor
   sudo rm -f /etc/nginx/sites-enabled/default
   sudo nginx -t && sudo systemctl reload nginx
   sudo certbot --nginx -d YOUR_DOMAIN
   sudo systemctl daemon-reload
   sudo systemctl enable --now ai-regulation-monitor
   ```

6. Проверьте запуск и журналы:

   ```bash
   curl -f http://127.0.0.1:5000/healthz
   sudo systemctl status ai-regulation-monitor
   sudo journalctl -u ai-regulation-monitor -f
   ```

После HTTPS-проверки приложение получает правильный протокол через `AI_MONITOR_PROXY_FIX=1`, а cookie остаётся защищённой благодаря `AI_MONITOR_HTTPS=1`. История автоматически хранит не более 20 Excel-отчётов, поэтому диск не будет бесконтрольно заполняться.

### Роли

- `viewer` — просмотр материалов и скачивание готовых Excel-отчётов.
- `operator` — возможности `viewer` и запуск ручного обновления.
- `admin` — возможности `operator`, очистка истории и просмотр статуса SMTP-настройки.

### Обновление приложения

Перед обновлением сохраните `/var/lib/ai-regulation-monitor/`, затем:

```bash
sudo systemctl stop ai-regulation-monitor
sudo -u ai-monitor git -C /opt/ai-regulation-monitor pull --ff-only
sudo -u ai-monitor /opt/ai-regulation-monitor/.venv/bin/pip install -r /opt/ai-regulation-monitor/requirements.txt
sudo systemctl start ai-regulation-monitor
```

Проверка Yandex SMTP на сервере использует те же переменные, что и сервис, и отправляет одно тестовое письмо:

```bash
sudo -u ai-monitor /opt/ai-regulation-monitor/.venv/bin/python /opt/ai-regulation-monitor/quality_assurance/tools/smtp_test.py --env-file /etc/ai-regulation-monitor.env
```
