import argparse
import json
import os
import socket
import ssl
import smtplib
import sys
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
PLACEHOLDERS = {"your-login@yandex.ru", "your-address@gmail.com", "example@yandex.ru", "replace-with-email"}


def load_dotenv_file(path: Path = PROJECT_ROOT / ".env") -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def env_bool(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).lower() in {"1", "true", "yes", "on"}


def load_config(config_file: Path) -> dict:
    """Match the application's environment-first SMTP configuration."""
    config = {
        "enabled": env_bool("AI_MONITOR_EMAIL_ENABLED"),
        "recipients": [
            value.strip() for value in os.environ.get("AI_MONITOR_EMAIL_RECIPIENTS", "").split(",")
            if value.strip()
        ],
        "smtp_host": os.environ.get("AI_MONITOR_SMTP_HOST", ""),
        "smtp_port": os.environ.get("AI_MONITOR_SMTP_PORT", "465"),
        "smtp_username": os.environ.get("AI_MONITOR_SMTP_USERNAME", ""),
        "from_email": os.environ.get("AI_MONITOR_FROM_EMAIL", ""),
        "use_ssl": env_bool("AI_MONITOR_SMTP_SSL", "1"),
        "use_tls": env_bool("AI_MONITOR_SMTP_TLS", "0"),
        "timeout": os.environ.get("AI_MONITOR_SMTP_TIMEOUT", "90"),
    }
    if not config_file.exists():
        return config
    file_config = json.loads(config_file.read_text(encoding="utf-8"))
    if not isinstance(file_config, dict):
        raise ValueError("email_config.json must contain an object")
    return {**config, **file_config}


def config_value(config: dict, key: str, env_key: str, default=None):
    for value in (config.get(key), os.environ.get(env_key), default):
        candidate = str(value or "").strip()
        if candidate and candidate.lower() not in PLACEHOLDERS:
            return candidate
    return None


def config_bool(config: dict, key: str, default: bool = False) -> bool:
    value = config.get(key, default)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def tcp_probe(host: str, port: int, timeout: int) -> bool:
    print(f"TCP-проверка {host}:{port} ...", end=" ")
    try:
        with socket.create_connection((host, port), timeout=timeout):
            print("OK")
            return True
    except Exception as exc:
        print(f"ERROR: {exc}")
        return False


def print_connection_help(exc: Exception) -> None:
    text = str(exc)
    print("")
    print("Что это обычно значит:")
    if "handshake operation timed out" in text or "timed out" in text:
        print("  - TLS/SSL-соединение блокируется или очень долго не отвечает.")
        print("  - Часто помогает переключение между 465 SSL и 587 STARTTLS.")
        print("  - Иногда исходящий SMTP режет антивирус, корпоративная сеть, Wi-Fi или провайдер.")
    if "Username and Password not accepted" in text or "Application-specific password required" in text:
        print("  - Для Яндекс.Почты нужен пароль приложения для Почты, а не обычный пароль аккаунта.")
    print("")
    print("Что попробовать:")
    print("  1. Если сейчас порт 465: поставьте smtp_port=587, use_tls=true, use_ssl=false.")
    print("  2. Если сейчас порт 587: поставьте smtp_port=465, use_tls=false, use_ssl=true.")
    print("  3. Увеличьте timeout до 90.")
    print("  4. Попробуйте другую сеть, например мобильный интернет.")
    print("  5. Проверьте, не блокирует ли SMTP антивирус или firewall.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Send one test email using the monitor SMTP settings.")
    parser.add_argument(
        "--env-file",
        default=os.environ.get("AI_MONITOR_ENV_FILE", PROJECT_ROOT / ".env"),
        help="Path to .env or systemd EnvironmentFile",
    )
    args = parser.parse_args()
    load_dotenv_file(Path(args.env_file))
    data_dir = Path(os.environ.get("AI_MONITOR_DATA_DIR", PROJECT_ROOT / "data"))
    config_file = data_dir / "email_config.json"
    try:
        config = load_config(config_file)
    except Exception as exc:
        print(f"ERROR: не удалось загрузить SMTP-настройки: {exc}")
        return 1

    recipients = [email for email in config.get("recipients", []) if email]
    host = config_value(config, "smtp_host", "AI_MONITOR_SMTP_HOST")
    port = int(config_value(config, "smtp_port", "AI_MONITOR_SMTP_PORT", 465))
    username = config_value(config, "smtp_username", "AI_MONITOR_SMTP_USERNAME")
    password = config_value(config, "smtp_password", "AI_MONITOR_SMTP_PASSWORD")
    sender = config_value(config, "from_email", "AI_MONITOR_FROM_EMAIL") or username
    use_tls = config_bool(config, "use_tls", False)
    use_ssl = config_bool(config, "use_ssl", True) or config_bool(config, "smtp_ssl", False)
    if use_ssl:
        use_tls = False
    timeout = int(config_value(config, "timeout", "AI_MONITOR_SMTP_TIMEOUT", 45))

    missing = []
    if not recipients:
        missing.append("recipients")
    if not host:
        missing.append("smtp_host")
    if not sender:
        missing.append("from_email или smtp_username")
    if not username:
        missing.append("smtp_username")
    if not password:
        missing.append("smtp_password")

    if missing:
        print("ERROR: SMTP-тест невозможен, не заполнены поля:")
        for item in missing:
            print(f"  - {item}")
        return 1

    msg = EmailMessage()
    msg["Subject"] = "TechRegulation Monitor: Yandex SMTP test"
    msg["From"] = sender
    msg["To"] = ", ".join(recipients)
    msg.set_content(
        "Тестовое письмо TechRegulation Monitor.\n\n"
        f"Время отправки: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        "Если это письмо пришло, SMTP-сервер настроен корректно.\n"
    )

    print(f"Подключение к SMTP: {host}:{port}")
    print(f"Режим: {'SSL' if use_ssl else 'STARTTLS' if use_tls else 'без TLS'}")
    print(f"Таймаут: {timeout} сек.")
    print(f"Отправитель: {sender}")
    print(f"Получатели: {', '.join(recipients)}")

    if not tcp_probe(host, port, timeout):
        print_connection_help(RuntimeError("TCP connection failed"))
        return 1

    try:
        context = ssl.create_default_context()
        if use_ssl:
            smtp_server = smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)
        else:
            smtp_server = smtplib.SMTP(host, port, timeout=timeout)
        with smtp_server as server:
            server.ehlo()
            if use_tls and not use_ssl:
                server.starttls(context=context)
                server.ehlo()
            server.login(username, password)
            server.send_message(msg)
    except Exception as exc:
        print(f"ERROR: письмо не отправлено: {exc}")
        print_connection_help(exc)
        return 1

    print("OK: тестовое письмо успешно отправлено")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
