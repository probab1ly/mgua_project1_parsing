import hashlib
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

import app
import scraper


def password_hash(password: str) -> str:
    salt = "test-salt"
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        10_000,
    ).hex()
    return f"pbkdf2_sha256$10000${salt}${digest}"


class AppSecurityTests(unittest.TestCase):
    def setUp(self):
        self.original_users = dict(app.USERS)
        self.original_dummy = app.DUMMY_PASSWORD_HASH
        app.USERS.clear()
        app.USERS["tester"] = {"password_hash": password_hash("Secure1!"), "role": "admin"}
        app.DUMMY_PASSWORD_HASH = password_hash("dummy-password")
        app.LOGIN_ATTEMPTS.clear()
        app.app.config.update(TESTING=True)
        self.client = app.app.test_client()

    def tearDown(self):
        app.USERS.clear()
        app.USERS.update(self.original_users)
        app.DUMMY_PASSWORD_HASH = self.original_dummy
        app.LOGIN_ATTEMPTS.clear()

    def csrf(self):
        with self.client.session_transaction() as session:
            session["_csrf_token"] = "test-csrf"
        return "test-csrf"

    def authenticate(self):
        token = self.csrf()
        response = self.client.post(
            "/login",
            data={
                "username": "tester",
                "password": "Secure1!",
                "_csrf_token": token,
            },
        )
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as session:
            return session["_csrf_token"]

    def test_login_rejects_missing_csrf(self):
        response = self.client.post(
            "/login",
            data={"username": "tester", "password": "Secure1!"},
        )
        self.assertEqual(response.status_code, 400)

    def test_open_redirect_is_blocked(self):
        token = self.csrf()
        response = self.client.post(
            "/login?next=https://evil.example/phishing",
            data={
                "username": "tester",
                "password": "Secure1!",
                "_csrf_token": token,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/")

    def test_login_rate_limit(self):
        token = self.csrf()
        for _ in range(app.LOGIN_RATE_MAX_ATTEMPTS):
            response = self.client.post(
                "/login",
                data={
                    "username": "tester",
                    "password": "wrong",
                    "_csrf_token": token,
                },
            )
            self.assertEqual(response.status_code, 200)
        response = self.client.post(
            "/login",
            data={
                "username": "tester",
                "password": "wrong",
                "_csrf_token": token,
            },
        )
        self.assertEqual(response.status_code, 429)

    def test_refresh_requires_csrf(self):
        self.authenticate()
        response = self.client.post("/api/refresh")
        self.assertEqual(response.status_code, 403)

    def test_refresh_accepts_valid_csrf(self):
        token = self.authenticate()
        with patch.object(app, "acquire_refresh_lock", return_value=True), patch.object(
            app, "background_refresh"
        ):
            response = self.client.post(
                "/api/refresh",
                headers={"X-CSRF-Token": token},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["status"], "started")

    def test_api_pagination_validation(self):
        self.authenticate()
        self.assertEqual(self.client.get("/api/articles?page=abc").status_code, 400)
        self.assertEqual(self.client.get("/api/articles?page=0").status_code, 400)
        self.assertEqual(self.client.get("/api/articles?per_page=0").status_code, 400)
        self.assertEqual(self.client.get("/api/articles?per_page=-1").status_code, 400)
        self.assertEqual(self.client.get("/api/articles?per_page=51").status_code, 400)

    def test_invalid_mode_is_rejected(self):
        self.authenticate()
        self.assertEqual(self.client.get("/api/articles?mode=invalid").status_code, 400)
        self.assertEqual(self.client.get("/api/stats?mode=invalid").status_code, 400)

    def test_security_headers_and_no_cors(self):
        response = self.client.get("/login", headers={"Origin": "https://evil.example"})
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
        self.assertNotIn("script-src 'self' 'unsafe-inline'", response.headers["Content-Security-Policy"])
        self.assertNotIn("Access-Control-Allow-Origin", response.headers)

    def test_authenticated_interface_uses_nonce_and_private_cache_control(self):
        self.authenticate()
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"<script nonce=", response.data)
        self.assertNotIn(b"onclick=", response.data)
        self.assertEqual(response.headers["Cache-Control"], "no-store, private")

    def test_roles_protect_destructive_and_email_operations(self):
        app.USERS["viewer"] = {"password_hash": password_hash("Viewer1!"), "role": "viewer"}
        app.USERS["operator"] = {"password_hash": password_hash("Operator1!"), "role": "operator"}
        viewer = app.app.test_client()
        operator = app.app.test_client()
        for client, username, password in ((viewer, "viewer", "Viewer1!"), (operator, "operator", "Operator1!")):
            with client.session_transaction() as state:
                state["_csrf_token"] = "role-csrf"
            self.assertEqual(client.post("/login", data={"username": username, "password": password, "_csrf_token": "role-csrf"}).status_code, 302)
        self.assertEqual(viewer.post("/api/refresh", headers={"X-CSRF-Token": "role-csrf"}).status_code, 403)
        self.assertEqual(operator.delete("/api/history", headers={"X-CSRF-Token": "role-csrf"}).status_code, 403)
        self.assertEqual(operator.get("/api/email/status").status_code, 403)

    def test_default_secret_is_not_used(self):
        self.assertNotEqual(
            app.app.secret_key,
            "change-this-secret-key-before-production",
        )


    def test_healthz_is_public_and_minimal(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"status": "ok"})

    def test_internal_app_is_not_indexed(self):
        response = self.client.get("/robots.txt")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Disallow: /", response.data)
        login = self.client.get("/login")
        self.assertIn(b'content="noindex,nofollow,noarchive"', login.data)

    def test_diagnostic_transport_error_is_sanitized(self):
        message = (
            "HTTPSConnectionPool(host='example.test', port=443): "
            "Max retries exceeded with url: /feed"
        )
        sanitized = app.sanitize_diagnostic_message(message)
        self.assertNotIn("HTTPSConnectionPool", sanitized)
        self.assertIn("соединение", sanitized.lower())


class DataQualityTests(unittest.TestCase):
    def test_term_positions_skips_invalid_terms(self):
        positions = scraper.term_positions("ai law", ["ai", None, ""])  # type: ignore[list-item]
        self.assertEqual(positions, [0])

    def test_malicious_url_is_rejected(self):
        malicious = 'https://www.nist.gov/" onmouseover="alert(1)'
        self.assertFalse(scraper.is_valid_url(malicious))
        self.assertFalse(scraper.is_allowed_source_url(malicious))

    def test_private_or_non_default_port_urls_are_rejected(self):
        self.assertFalse(scraper.is_allowed_source_url("http://127.0.0.1:5000/admin"))
        self.assertFalse(scraper.is_allowed_source_url("https://www.nist.gov:8443/test"))

    def test_similar_but_distinct_legal_events_are_not_merged(self):
        base = {
            "country": "USA",
            "date": "2026-06-20T00:00:00+00:00",
            "legal_update_type": "Проект / рассмотрение",
        }
        left = {**base, "title": "Senate introduces artificial intelligence accountability bill", "link": "https://www.congress.gov/bill-a"}
        right = {**base, "title": "Senate introduces artificial intelligence transparency bill", "link": "https://www.congress.gov/bill-b"}
        self.assertFalse(scraper.articles_are_duplicate(left, right))

    def test_excel_formula_is_neutralized(self):
        article = {
            "date": "2026-06-20",
            "country": "EU",
            "category": "Законодательство",
            "source": "Test",
            "title": '=HYPERLINK("https://evil.example","Open")',
            "summary": "+SUM(1,1)",
            "link": "https://www.nist.gov/test",
            "strict_match": True,
            "nlp_label": "strict",
            "nlp_confidence": 99,
            "nlp_reason": "test",
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.xlsx"
            app.build_excel_report([article], [], "2026-06-20T00:00:00+00:00", path)
            workbook = load_workbook(path, data_only=False)
            sheet = workbook.worksheets[0]
            self.assertEqual(sheet["H2"].data_type, "s")
            self.assertTrue(sheet["H2"].value.startswith("'="))
            self.assertTrue(sheet["I2"].value.startswith("'+"))


    def test_yandex_email_placeholders_are_not_ready(self):
        old_config = app.EMAIL_CONFIG_FILE
        try:
            with tempfile.TemporaryDirectory() as directory, patch.dict(
                os.environ,
                {
                    "AI_MONITOR_SMTP_PASSWORD": "test-password",
                    "AI_MONITOR_SMTP_USERNAME": "",
                    "AI_MONITOR_FROM_EMAIL": "",
                },
                clear=False,
            ):
                config = Path(directory) / "email_config.json"
                config.write_text(
                    json.dumps(
                        {
                            "enabled": True,
                            "smtp_host": "smtp.yandex.ru",
                            "smtp_port": 465,
                            "smtp_username": "your-login@yandex.ru",
                            "from_email": "your-login@yandex.ru",
                            "use_ssl": True,
                            "use_tls": False,
                            "recipients": ["receiver@example.test"],
                        }
                    ),
                    encoding="utf-8",
                )
                app.EMAIL_CONFIG_FILE = config
                status = app.email_status_payload()
                self.assertFalse(status["smtp_username_set"])
                self.assertFalse(status["from_email_set"])
                self.assertFalse(status["ready"])
        finally:
            app.EMAIL_CONFIG_FILE = old_config

    def test_yandex_email_uses_ssl_without_starttls(self):
        old_config = app.EMAIL_CONFIG_FILE
        try:
            with tempfile.TemporaryDirectory() as directory, patch.dict(
                os.environ,
                {"AI_MONITOR_SMTP_PASSWORD": "app-password"},
                clear=False,
            ):
                config = Path(directory) / "email_config.json"
                config.write_text(
                    json.dumps(
                        {
                            "enabled": True,
                            "smtp_host": "smtp.yandex.ru",
                            "smtp_port": 465,
                            "smtp_username": "sender@yandex.ru",
                            "from_email": "sender@yandex.ru",
                            "use_ssl": True,
                            "use_tls": False,
                            "recipients": ["receiver@example.test"],
                        }
                    ),
                    encoding="utf-8",
                )
                app.EMAIL_CONFIG_FILE = config
                with patch.object(app.smtplib, "SMTP_SSL") as smtp_ssl, patch.object(app.smtplib, "SMTP") as smtp:
                    server = smtp_ssl.return_value.__enter__.return_value
                    self.assertTrue(app.send_email_notification("Subject", "Body"))
                    smtp.assert_not_called()
                    smtp_ssl.assert_called_once()
                    server.starttls.assert_not_called()
                    server.login.assert_called_once_with("sender@yandex.ru", "app-password")
                    server.send_message.assert_called_once()
        finally:
            app.EMAIL_CONFIG_FILE = old_config

    def test_cache_reclassifies_and_drops_irrelevant_article(self):
        valid = {
            "title": "Artificial Intelligence Act final rule adopted",
            "summary": "The regulator adopted binding requirements for AI systems.",
            "link": "https://www.nist.gov/test-ai-law",
            "date": "2026-06-01T00:00:00+00:00",
            "source": "NIST News",
            "country": "USA",
            "category": "Стандарты",
            "nlp_label": "strict",
            "filter_mode": "strict",
        }
        irrelevant = {
            "title": "Advisory Committee on Medical Uses of Isotopes",
            "summary": "Routine meeting notice.",
            "link": "https://www.federalregister.gov/documents/test",
            "date": "2026-06-01T00:00:00+00:00",
            "source": "Federal Register (официальный API)",
            "country": "USA",
            "category": "Регулятор",
            "nlp_label": "strict",
            "filter_mode": "strict",
        }
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "cache.json"
            cache.write_text(
                json.dumps(
                    {
                        "cache_version": app.CACHE_VERSION,
                        "sources_count": len(app.ALL_SOURCES),
                        "articles": [valid, irrelevant],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            old_cache = app.CACHE_FILE
            old_mtime = app._cache_file_mtime
            try:
                app.CACHE_FILE = cache
                self.assertTrue(app.load_cache_from_disk())
                links = {item["link"] for item in app._cache["articles"]}
                self.assertIn(valid["link"], links)
                self.assertNotIn(irrelevant["link"], links)
            finally:
                app.CACHE_FILE = old_cache
                app._cache_file_mtime = old_mtime

    def test_diagnostics_are_restored_from_latest_excel_report(self):
        with tempfile.TemporaryDirectory() as directory:
            old_dir = app.HISTORY_DIR
            old_index = app.HISTORY_INDEX_FILE
            try:
                app.HISTORY_DIR = Path(directory)
                app.HISTORY_INDEX_FILE = app.HISTORY_DIR / "history.json"
                report = app.HISTORY_DIR / "update_test.xlsx"
                workbook = app.Workbook()
                sheet = workbook.active
                sheet.title = "Диагностика"
                sheet.append([
                    "Источник", "Страна", "Статус", "Найдено", "Принято",
                    "Строгих", "Расширенных", "Отклонено", "Сообщение", "URL",
                ])
                sheet.append([
                    "NIST News", "USA", "Успешно", 8, 2, 1, 1, 6,
                    "ok", "https://www.nist.gov/news-events/news/rss.xml",
                ])
                workbook.save(report)
                app.write_history_index([{"id": "test", "excel_file": report.name}])

                diagnostics = app.restore_latest_diagnostics_from_history()
                nist = next(item for item in diagnostics if item["name"] == "NIST News")
                self.assertEqual(nist["status"], "ok")
                self.assertEqual(nist["raw_count"], 8)
                self.assertEqual(nist["accepted_count"], 2)
                self.assertEqual(len(diagnostics), len(app.ALL_SOURCES))
            finally:
                app.HISTORY_DIR = old_dir
                app.HISTORY_INDEX_FILE = old_index

    def test_history_links_prevent_old_materials_from_being_reported_as_new(self):
        with tempfile.TemporaryDirectory() as directory:
            old_dir = app.HISTORY_DIR
            old_index = app.HISTORY_INDEX_FILE
            try:
                app.HISTORY_DIR = Path(directory)
                app.HISTORY_INDEX_FILE = app.HISTORY_DIR / "history.json"
                report = app.HISTORY_DIR / "update_test.xlsx"
                workbook = app.Workbook()
                sheet = workbook.active
                sheet.title = "Материалы"
                sheet.append(["URL"])
                sheet.append(["https://www.nist.gov/news-events/news/known-ai-rule"])
                workbook.save(report)
                app.write_history_index([{"id": "test", "excel_file": report.name}])

                known_link = "https://www.nist.gov/news-events/news/known-ai-rule"
                history_links = app.load_history_article_links()
                self.assertIn(known_link, history_links)

                articles = [
                    {"title": "Already known", "summary": "", "link": known_link},
                    {"title": "New rule", "summary": "", "link": "https://www.nist.gov/news-events/news/new-ai-rule"},
                ]
                with patch.object(app, "send_email_notification", return_value=True) as send:
                    app.notify_about_refresh(history_links, articles, [])
                body = send.call_args.args[1]
                self.assertIn("Новых материалов: 1.", body)
                self.assertIn("New rule", body)
                self.assertNotIn("Already known", body)
            finally:
                app.HISTORY_DIR = old_dir
                app.HISTORY_INDEX_FILE = old_index

    def test_refresh_failure_is_exposed(self):
        with patch.object(app, "fetch_all_articles", side_effect=RuntimeError("source failure")), patch.object(
            app, "release_refresh_lock"
        ):
            app.refresh_articles(lock_acquired=True)
        self.assertEqual(app._cache["refresh_status"], "failed")
        self.assertIn("source failure", app._cache["refresh_error"])

    def test_history_clear_requires_csrf_and_removes_reports(self):
        with tempfile.TemporaryDirectory() as directory:
            old_dir = app.HISTORY_DIR
            old_index = app.HISTORY_INDEX_FILE
            old_users = dict(app.USERS)
            try:
                app.USERS["tester"] = {"password_hash": "pbkdf2_sha256$1$00$00", "role": "admin"}
                app.HISTORY_DIR = Path(directory)
                app.HISTORY_INDEX_FILE = Path(directory) / "history.json"
                report = Path(directory) / "update_test.xlsx"
                report.write_bytes(b"xlsx")
                app.write_history_index([{"id": "test", "excel_file": report.name}])
                client = app.app.test_client()
                with client.session_transaction() as session:
                    session["user"] = "tester"
                    session["_csrf_token"] = "test-csrf"
                self.assertEqual(client.delete("/api/history").status_code, 403)
                response = client.delete("/api/history", headers={"X-CSRF-Token": "test-csrf"})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(app.read_history_index(), [])
                self.assertFalse(report.exists())
            finally:
                app.HISTORY_DIR = old_dir
                app.HISTORY_INDEX_FILE = old_index
                app.USERS.clear()
                app.USERS.update(old_users)

    def test_history_updates_do_not_lose_records(self):
        with tempfile.TemporaryDirectory() as directory:
            old_dir = app.HISTORY_DIR
            old_index = app.HISTORY_INDEX_FILE
            old_builder = app.build_excel_report
            try:
                app.HISTORY_DIR = Path(directory)
                app.HISTORY_INDEX_FILE = Path(directory) / "history.json"
                app.build_excel_report = lambda articles, diagnostics, updated_at, path: path.touch()
                barrier = threading.Barrier(2)

                def worker():
                    barrier.wait()
                    app.save_update_history([], [])

                threads = [threading.Thread(target=worker) for _ in range(2)]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join()
                self.assertEqual(len(app.read_history_index()), 2)
            finally:
                app.HISTORY_DIR = old_dir
                app.HISTORY_INDEX_FILE = old_index
                app.build_excel_report = old_builder

    def test_history_pruning_keeps_newest_reports_and_deletes_old_files(self):
        with tempfile.TemporaryDirectory() as directory:
            old_dir = app.HISTORY_DIR
            try:
                app.HISTORY_DIR = Path(directory)
                reports = []
                for index in range(3):
                    report = app.HISTORY_DIR / f"update_{index}.xlsx"
                    report.write_bytes(b"xlsx")
                    reports.append({"id": str(index), "excel_file": report.name})

                kept, deleted_files, failed_files = app.prune_update_history(reports, max_records=2)
                self.assertEqual([item["id"] for item in kept], ["0", "1"])
                self.assertEqual(deleted_files, 1)
                self.assertEqual(failed_files, 0)
                self.assertTrue((app.HISTORY_DIR / "update_0.xlsx").exists())
                self.assertTrue((app.HISTORY_DIR / "update_1.xlsx").exists())
                self.assertFalse((app.HISTORY_DIR / "update_2.xlsx").exists())
            finally:
                app.HISTORY_DIR = old_dir


if __name__ == "__main__":
    unittest.main()
