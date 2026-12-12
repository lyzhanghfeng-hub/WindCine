import logging
import os
import re
import sys


class SensitiveDataFilter(logging.Filter):
    """全局日志脱敏过滤器：自动屏蔽用户名、密码、API Key、Authorization 头及 URL 内嵌账密"""

    def __init__(self, extra_secrets=None):
        super().__init__()
        common_words = {"admin", "root", "user", "guest", "test", "none", "null", "true", "false"}
        self.secrets = []
        for s in (extra_secrets or []):
            if s is not None:
                val = str(s).strip()
                if len(val) >= 3 and val.lower() not in common_words and val not in self.secrets:
                    self.secrets.append(val)

        self.patterns = [
            (re.compile(r'(?i)(api_key|token|password|passwd|pwd|secret|username|user)=([^&\s\'"]+)'), r'\1=***'),
            (re.compile(r'(?i)(Authorization["\']?\s*[:=]\s*["\']?(?:Basic|Bearer)\s+)([^\s"\',}]+)'), r'\1***'),
            (re.compile(r'(https?://)([^:\s/@]+):([^@\s/]+)(@)'), r'\1***:***@'),
            (re.compile(r'(?i)(["\']?(?:WEBDAV_USER|WEBDAV_PASS|TMDB_API_KEY|username|user|password|passwd|api_key|secret)["\']?\s*[:=]\s*["\']?)([^"\'\s,}]+)'), r'\1***'),
        ]

    def add_secret(self, secret: str):
        common_words = {"admin", "root", "user", "guest", "test", "none", "null", "true", "false"}
        if secret is not None:
            val = str(secret).strip()
            if len(val) >= 3 and val.lower() not in common_words and val not in self.secrets:
                self.secrets.append(val)

    def _mask(self, text: str) -> str:
        if not isinstance(text, str):
            return text
        for secret in self.secrets:
            if secret in text:
                text = text.replace(secret, "***")
        for pattern, repl in self.patterns:
            text = pattern.sub(repl, text)
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        if record.msg:
            record.msg = self._mask(str(record.msg))
        if record.args:
            if isinstance(record.args, dict):
                record.args = {k: self._mask(v) if isinstance(v, str) else v for k, v in record.args.items()}
            elif isinstance(record.args, tuple):
                record.args = tuple(self._mask(a) if isinstance(a, str) else a for a in record.args)

        if record.exc_info and not record.exc_text:
            formatter = logging.Formatter()
            record.exc_text = self._mask(formatter.formatException(record.exc_info))
        elif record.exc_text:
            record.exc_text = self._mask(record.exc_text)
        return True


def setup_logging(log_file: str = "windcine.log", config: dict = None) -> SensitiveDataFilter:
    """初始化全局脱敏日志，支持通过 config.json 的 logging.enabled 开关控制是否写文件"""
    cfg = config or {}
    log_enabled = cfg.get("logging", {}).get("enabled", True)

    secrets = [
        os.getenv("WEBDAV_USER"),
        os.getenv("WEBDAV_PASS"),
        os.getenv("TMDB_API_KEY"),
        cfg.get("webdav", {}).get("username"),
        cfg.get("webdav", {}).get("password"),
        cfg.get("tmdb", {}).get("api_key"),
    ]
    log_filter = SensitiveDataFilter(extra_secrets=secrets)
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] [%(name)s] %(message)s")

    root_logger = logging.getLogger()
    root_logger.handlers.clear()

    if not log_enabled:
        root_logger.setLevel(logging.CRITICAL + 1)
        root_logger.addHandler(logging.NullHandler())
    else:
        root_logger.setLevel(logging.INFO)
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setFormatter(formatter)
        file_handler.addFilter(log_filter)
        root_logger.addHandler(file_handler)

        if sys.stdout is not None:
            console_handler = logging.StreamHandler(sys.stdout)
            console_handler.setFormatter(formatter)
            console_handler.addFilter(log_filter)
            root_logger.addHandler(console_handler)

    for uvi_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvi_logger = logging.getLogger(uvi_name)
        uvi_logger.handlers.clear()
        uvi_logger.propagate = True

    return log_filter
