from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.features.sockstun.config import load_sockstun_config
from gui.services.common import project_path, read_text_lines, write_text_lines


@dataclass
class ProxyWriteResult:
    added: int = 0
    duplicates: int = 0
    invalid_count: int = 0
    invalid_lines: list[str] = field(default_factory=list)
    deleted: int = 0
    errors: list[str] = field(default_factory=list)


class ProxiesDataService:
    COUNTRY_CODE_PATTERN = re.compile(r"static-([A-Za-z]{2})-ip-", re.IGNORECASE)

    def __init__(self):
        socks_path = self._resolve_socks_proxy_path()
        http_path = project_path("app/features/proxy/http-proxy-list.txt")

        self.pool_map: dict[str, dict[str, Any]] = {
            "SOCKS5": {
                "label": f"SOCKS5 ({socks_path.name})",
                "path": socks_path,
                "proxy_type": "SOCKS5",
                "expected_format": "host:port OR host:port:user:pass",
                "auth_mode": "optional",
            },
            "HTTP": {
                "label": f"HTTP ({http_path.name})",
                "path": http_path,
                "proxy_type": "HTTP",
                "expected_format": "host:port:user:pass",
                "auth_mode": "required",
            },
        }
        for cfg in self.pool_map.values():
            path = cfg["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                path.write_text("", encoding="utf-8")

    def _resolve_socks_proxy_path(self) -> Path:
        """
        Resolve SOCKS5 proxy list path using the same source as CLI/runtime:
        app.features.sockstun.config.load_sockstun_config().
        """
        try:
            cfg = load_sockstun_config()
            raw = cfg.proxy_list_path
        except Exception:
            raw = Path("app/features/proxy/proxy-list.txt")
        return self._resolve_to_absolute(raw)

    def _resolve_to_absolute(self, raw: Path | str) -> Path:
        path = Path(raw)
        if path.is_absolute():
            return path
        return project_path(str(path))

    def pool_choices(self) -> list[str]:
        return [cfg["label"] for cfg in self.pool_map.values()]

    def pool_specs(self) -> list[dict[str, str]]:
        specs: list[dict[str, str]] = []
        for key, cfg in self.pool_map.items():
            specs.append(
                {
                    "pool": key,
                    "label": str(cfg["label"]),
                    "source_file": str(cfg["path"]),
                    "source_name": str(Path(cfg["path"]).name),
                    "expected_format": str(cfg["expected_format"]),
                    "auth_mode": str(cfg["auth_mode"]),
                }
            )
        return specs

    def pool_info(self, pool_choice: str) -> dict[str, str]:
        pool_key = self.resolve_pool_key(pool_choice)
        cfg = self.pool_map[pool_key]
        return {
            "pool": pool_key,
            "label": str(cfg["label"]),
            "source_file": str(cfg["path"]),
            "source_name": str(Path(cfg["path"]).name),
            "expected_format": str(cfg["expected_format"]),
            "auth_mode": str(cfg["auth_mode"]),
        }

    def resolve_pool_key(self, pool_choice: str) -> str:
        token = str(pool_choice or "").strip().upper()
        if token in self.pool_map:
            return token
        for key, cfg in self.pool_map.items():
            if str(cfg["label"]).upper() == token:
                return key
        if "HTTP" in token:
            return "HTTP"
        return "SOCKS5"

    def load_entries(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for pool_key, cfg in self.pool_map.items():
            path: Path = cfg["path"]
            lines = read_text_lines(path)
            for file_line_no, raw in enumerate(lines, start=1):
                line = raw.strip().lstrip("\ufeff")
                if not line:
                    continue
                valid, parsed, reason = self._parse_proxy_line(line, pool_key=pool_key)
                country_code = self.extract_country_code(line)
                rows.append(
                    {
                        "pool": pool_key,
                        "proxy_type": cfg["proxy_type"],
                        "source_file": str(path),
                        "source_name": path.name,
                        "line_number": file_line_no,
                        "host": parsed.get("host", "") if parsed else "",
                        "port": str(parsed.get("port", "")) if parsed else "",
                        "username": parsed.get("username", "") if parsed else "",
                        "has_auth": self._has_auth(line, parsed),
                        "raw_line": line,
                        "detected_country_code": country_code,
                        "note": "-" if valid else f"invalid: {reason or 'format not supported'}",
                        "status": "valid" if valid else "invalid",
                    }
                )
        rows.sort(key=lambda item: (item["pool"], int(item["line_number"])))
        return rows

    def pool_summary(self) -> list[dict[str, Any]]:
        summary: list[dict[str, Any]] = []
        entries = self.load_entries()
        for pool_key, cfg in self.pool_map.items():
            pool_entries = [row for row in entries if row["pool"] == pool_key and row["status"] == "valid"]
            summary.append(
                {
                    "pool": pool_key,
                    "label": cfg["label"],
                    "source_file": str(cfg["path"]),
                    "total": len(pool_entries),
                    "available": len(pool_entries),  # available from file only
                    "consumed": 0,
                    "status": "healthy" if pool_entries else "empty",
                }
            )
        return summary

    def add_from_text(self, text: str, pool_choice: str) -> ProxyWriteResult:
        lines = [line for line in text.splitlines()]
        return self.add_lines(lines, pool_choice=pool_choice)

    def import_file(self, file_path: str, pool_choice: str) -> ProxyWriteResult:
        path = Path(file_path)
        if not path.exists():
            return ProxyWriteResult(errors=[f"file not found: {file_path}"])

        lines: list[str] = []
        if path.suffix.lower() == ".csv":
            try:
                with path.open("r", encoding="utf-8", newline="") as handle:
                    reader = csv.reader(handle)
                    for row in reader:
                        cells = [str(cell).strip() for cell in row if str(cell).strip()]
                        if not cells:
                            continue
                        if len(cells) == 1:
                            lines.append(cells[0])
                        elif len(cells) >= 4:
                            lines.append(f"{cells[0]}:{cells[1]}:{cells[2]}:{cells[3]}")
                        else:
                            lines.append(f"{cells[0]}:{cells[1]}")
            except Exception as exc:
                return ProxyWriteResult(errors=[f"csv parse error: {exc}"])
        else:
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except Exception as exc:
                return ProxyWriteResult(errors=[f"read error: {exc}"])
        return self.add_lines(lines, pool_choice=pool_choice)

    def add_lines(self, lines: list[str], *, pool_choice: str) -> ProxyWriteResult:
        pool_key = self.resolve_pool_key(pool_choice)
        path: Path = self.pool_map[pool_key]["path"]

        existing_lines = [line.strip().lstrip("\ufeff") for line in read_text_lines(path) if line.strip()]
        existing_set = set(existing_lines)

        added_lines: list[str] = []
        invalid_lines: list[str] = []
        duplicates = 0

        for raw in lines:
            line = str(raw).strip().lstrip("\ufeff")
            if not line:
                continue
            valid, _, reason = self._parse_proxy_line(line, pool_key=pool_key)
            if not valid:
                invalid_lines.append(f"{line} ({reason})")
                continue
            if line in existing_set:
                duplicates += 1
                continue
            existing_set.add(line)
            added_lines.append(line)

        if added_lines:
            with path.open("a", encoding="utf-8") as handle:
                for line in added_lines:
                    handle.write(line + "\n")

        return ProxyWriteResult(
            added=len(added_lines),
            duplicates=duplicates,
            invalid_count=len(invalid_lines),
            invalid_lines=invalid_lines,
        )

    def delete_entry(self, *, pool_key: str, line_number: int, raw_line: str | None = None) -> ProxyWriteResult:
        pool = self.resolve_pool_key(pool_key)
        path: Path = self.pool_map[pool]["path"]
        lines = read_text_lines(path)
        if not lines:
            return ProxyWriteResult(errors=["proxy file is empty"])

        idx = int(line_number) - 1
        removed = False

        if 0 <= idx < len(lines):
            candidate = lines[idx].strip()
            if (raw_line is None) or (candidate == raw_line.strip()):
                del lines[idx]
                removed = True

        if not removed and raw_line:
            target = raw_line.strip()
            for i, row in enumerate(lines):
                if row.strip() == target:
                    del lines[i]
                    removed = True
                    break

        if not removed:
            return ProxyWriteResult(errors=["selected proxy line was not found"])

        write_text_lines(path, lines)
        return ProxyWriteResult(deleted=1)

    def _parse_proxy_line(self, line: str, *, pool_key: str) -> tuple[bool, dict[str, Any] | None, str | None]:
        if pool_key == "HTTP":
            return self._parse_http_proxy_line(line)
        return self._parse_socks_proxy_line(line)

    def _parse_socks_proxy_line(self, line: str) -> tuple[bool, dict[str, Any] | None, str | None]:
        parts = [part.strip() for part in line.split(":")]
        if len(parts) not in {2, 4}:
            return False, None, "expected host:port or host:port:user:pass"

        host = parts[0]
        port_raw = parts[1]

        if not host:
            return False, None, "host is empty"
        if not port_raw.isdigit():
            return False, None, "port must be numeric"
        port = int(port_raw)
        if port < 1 or port > 65535:
            return False, None, "port out of range"

        username = ""
        password = ""
        if len(parts) == 4:
            username = parts[2]
            password = parts[3]
            if not username or not password:
                return False, None, "username/password must be non-empty"

        return True, {"host": host, "port": port, "username": username, "password": password}, None

    def _parse_http_proxy_line(self, line: str) -> tuple[bool, dict[str, Any] | None, str | None]:
        # Mirror app.features.my_telegram_local_browser.controller._parse_http_proxy_line
        parts = [part.strip() for part in str(line or "").strip().split(":", 3)]
        if len(parts) != 4:
            return False, None, "expected host:port:user:pass"

        host = parts[0]
        port_raw = parts[1]
        username = parts[2]
        password = parts[3]

        if not host:
            return False, None, "host is empty"
        if not username or not password:
            return False, None, "username/password are required"
        if not port_raw.isdigit():
            return False, None, "port must be numeric"

        port = int(port_raw)
        if port < 1 or port > 65535:
            return False, None, "port out of range"

        return True, {"host": host, "port": port, "username": username, "password": password}, None

    def _has_auth(self, line: str, parsed: dict[str, Any] | None) -> bool:
        if parsed and parsed.get("username"):
            return True
        parts = [part.strip() for part in str(line or "").split(":")]
        return len(parts) >= 4 and bool(parts[2]) and bool(parts[3])

    def extract_country_code(self, raw_line: str) -> str:
        text = str(raw_line or "").strip()
        if not text:
            return ""
        match = self.COUNTRY_CODE_PATTERN.search(text)
        if not match:
            return ""
        return str(match.group(1) or "").upper()
