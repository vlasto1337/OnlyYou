"""HappyWan Video Prime EDIT. Python 3.10+, стандартная библиотека."""
from __future__ import annotations

import http.client
import ipaddress
import json
import math
import os
from functools import wraps
from pathlib import Path
import re
import socket
import ssl
import time
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

MODEL = "happywan/video-prime"
INPUT_RATE = 33.6
OUTPUT_RATE = 56.0
_API = "api.kie.ai"
_FILES = "kieai.redpandaai.co"
_VIDEO = {".mp4": "video/mp4", ".mov": "video/quicktime"}
_IMAGE = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".webp": "image/webp", ".bmp": "image/bmp", ".gif": "image/gif",
    ".heic": "image/heic", ".heif": "image/heif", ".tif": "image/tiff",
    ".tiff": "image/tiff",
}
_STATES = {
    "waiting": "waiting", "pending": "waiting", "queuing": "queuing",
    "queued": "queuing", "generating": "generating", "processing": "generating",
    "running": "generating", "success": "success", "succeeded": "success",
    "fail": "fail", "failed": "fail", "error": "fail", "canceled": "fail",
    "cancelled": "fail",
}


class KieError(RuntimeError):
    """Безопасное сообщение для консоли. Ответы сервера в него не включаются."""


def _local_errors(action):
    # Не включать в исключения имена пользователей и абсолютные пути с диска.
    @wraps(action)
    def guarded(*args, **kwargs):
        try:
            return action(*args, **kwargs)
        except OSError:
            raise KieError("Ошибка чтения или записи. Проверьте файлы и статус дубля.") from None
    return guarded


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return n if math.isfinite(n) and n >= 0 else None


def estimate(seconds: float) -> float:
    """Оценка при равной длительности готового и входного видео."""
    seconds = _number(seconds)
    if seconds is None or not 2 <= seconds <= 45:
        raise ValueError("Для EDIT нужен ролик длительностью от 2 до 45 секунд.")
    return round(seconds * (INPUT_RATE + OUTPUT_RATE), 2)


def _key(key):
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]+", key):
        raise ValueError("Нужен корректный ключ KIE без пробелов.")


def _call(key, host, route, body=None, headers=None):
    """Только фиксированные хосты KIE. Перенаправление с Authorization запрещено."""
    _key(key)
    if host not in (_API, _FILES):
        raise KieError("Неизвестный адрес сервиса.")
    conn = http.client.HTTPSConnection(host, timeout=120)
    try:
        fields = {"Authorization": "Bearer " + key, "Accept": "application/json"}
        if headers:
            fields.update(headers)
        elif body is not None:
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            fields["Content-Type"] = "application/json"
        conn.request("GET" if body is None else "POST", route, body=body, headers=fields)
        with conn.getresponse() as res:
            if res.status != 200:
                raise KieError(f"KIE вернул HTTP {res.status}.")
            envelope = json.loads(res.read(2_000_000))
        if not isinstance(envelope, dict) or envelope.get("code") != 200:
            code = envelope.get("code") if isinstance(envelope, dict) else None
            hint = f" Код {code}." if type(code) is int and 400 <= code <= 599 else ""
            raise KieError("KIE отклонил запрос или не подтвердил его." + hint)
        return envelope.get("data")
    except KieError:
        raise
    except (http.client.HTTPException, OSError, TypeError, ValueError, RecursionError):
        raise KieError("Не удалось получить корректный ответ KIE.") from None
    finally:
        conn.close()


def balance(key: str) -> float:
    value = _number(_call(key, _API, "/api/v1/chat/credit"))
    if value is None:
        raise KieError("KIE не подтвердил доступный баланс.")
    return value


def _https(url):
    try:
        if not isinstance(url, str) or not re.fullmatch(r"[!-~]+", url) or "\\" in url:
            raise ValueError
        link = urlsplit(url)
        if (link.scheme != "https" or not link.hostname or link.port not in (443, None)
                or link.username is not None or link.password is not None or link.fragment):
            raise ValueError
        return link
    except ValueError:
        raise KieError("Сервис вернул недопустимую ссылку.") from None


def _file(path, video):
    ext = path.suffix.lower()
    formats, limit = (_VIDEO, 100_000_000) if video else (_IMAGE, 30_000_000)
    if ext not in formats or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError("Проверьте наличие, формат и размер " +
                         ("ролика." if video else "референсов."))


def _upload(key, path, video):
    """Передача частями. В multipart уходит только новое случайное имя."""
    ext = path.suffix.lower()
    mime = (_VIDEO if video else _IMAGE)[ext]
    boundary = "----OnlyYou" + uuid4().hex
    filename = uuid4().hex + ext
    parts = []
    for field, value in (("uploadPath", "video-studio/references"), ("fileName", filename)):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"\r\n\r\n{value}\r\n')
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                 f'filename="{filename}"\r\nContent-Type: {mime}\r\n\r\n')
    prefix = "".join(parts).encode("ascii")
    suffix = f"\r\n--{boundary}--\r\n".encode("ascii")

    def blocks(stream):
        yield prefix
        yield from iter(lambda: stream.read(1024 * 1024), b"")
        yield suffix

    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        if not 0 < size <= (100_000_000 if video else 30_000_000):
            raise KieError("Размер файла изменился, проверьте исходники.")
        data = _call(key, _FILES, "/api/file-stream-upload", blocks(stream), {
            "Content-Type": "multipart/form-data; boundary=" + boundary,
            "Content-Length": str(len(prefix) + size + len(suffix)),
        })
    url = data.get("downloadUrl") if isinstance(data, dict) else None
    _https(url)
    return url


def _write(path, obj):
    tmp = path.with_name(uuid4().hex + ".tmp")
    try:
        with tmp.open("x", encoding="utf-8") as f:
            json.dump(obj, f, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _id(data, key):
    value = data.get("taskId") if isinstance(data, dict) else None
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,256}", value):
        raise KieError("Отсутствует корректный идентификатор задачи.")
    if value == key or (len(key) >= 8 and key in value):
        raise KieError("Недопустимый идентификатор задачи.")
    return value


def _reserve(folder):
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / "task.json").exists() or (folder / "result.mp4").exists():
        raise KieError("Дубль уже существует. Используйте fetch.")
    try:
        with (folder / "status.json").open("x", encoding="utf-8") as stream:
            json.dump({"state": "uploading"}, stream)
    except FileExistsError:
        raise KieError("Отправка уже начата. Проверьте статус этого дубля.") from None


@_local_errors
def submit(key: str, run_dir: Path, video: Path, images: list[Path], prompt: str,
           max_credits: float, seconds: float) -> dict:
    """Одна попытка createTask на каталог. Секунды берутся из подготовленного видео."""
    _key(key)
    folder, video = Path(run_dir), Path(video)
    if not isinstance(images, (list, tuple)) or not 1 <= len(images) <= 50:
        raise ValueError("Нужно от 1 до 50 изображений.")
    refs = [Path(p) for p in images]
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 20_000:
        raise ValueError("Нужен текст задания до 20 000 символов.")
    cost, cap = estimate(seconds), _number(max_credits)
    if cap is None or cap < cost:
        raise ValueError("Оценка превышает лимит или лимит некорректен.")
    _file(video, True)
    for path in refs:
        _file(path, False)
    if any((folder / f).exists() for f in ("task.json", "status.json", "result.mp4")):
        raise KieError("Дубль уже существует. Проверьте статус или используйте fetch.")
    if balance(key) < cost:
        raise KieError("Недостаточно кредитов KIE по оценке.")
    _reserve(folder)
    status = folder / "status.json"
    try:
        links = [_upload(key, ref, False) for ref in refs]
        clip = _upload(key, video, True)
        request = {"model": MODEL, "input": {
            "prompt": prompt.strip(), "reference_task_type": "edit",
            "reference_video_urls": [clip], "reference_image_urls": links,
            "resolution": "1080P", "aspect_ratio": "adaptive", "duration": -1,
            "audio": False, "output_format": "mp4", "dynamic_range": "sdr",
        }}
    except (OSError, KieError):
        _write(status, {"state": "upload_failed"})
        raise KieError("Загрузка не завершена. Создание задачи не вызывалось.") from None

    # После этой отметки даже при обрыве связи повторный POST запрещён.
    _write(status, {"state": "submitting"})
    try:
        reply = _call(key, _API, "/api/v1/jobs/createTask", request)
        job_id = _id(reply, key)
        _write(folder / "task.json", {"taskId": job_id, "model": MODEL})
    except (OSError, KieError):
        _write(status, {"state": "uncertain"})
        raise KieError("Создание не подтверждено. Проверьте историю KIE перед повтором.") from None
    result = {"state": "submitted", "estimate": cost}
    _write(status, result)
    return result


def _public_connection(host):
    # Один DNS-запрос. К открытому IP подключаемся с TLS-проверкой исходного имени.
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    for entry in addresses:
        address = ipaddress.ip_address(entry[4][0])
        if not address.is_global or address.is_multicast:
            raise KieError("Ссылка результата ведёт на непубличный адрес.")
    for entry in addresses:
        try:
            raw = socket.create_connection((entry[4][0], 443), timeout=120)
        except OSError:
            continue
        conn = http.client.HTTPSConnection(host, timeout=120)
        try:
            conn.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
            return conn
        except OSError:
            raw.close()
            raise
    raise KieError("Сервер результата недоступен.")


def _mp4(path):
    """Проверка контейнера без декодирования кадров."""
    size = path.stat().st_size
    found = set()
    with path.open("rb") as f:
        while f.tell() < size:
            start = f.tell()
            block = f.read(8)
            if len(block) != 8:
                return False
            length = int.from_bytes(block[:4], "big")
            if length == 1:
                length = int.from_bytes(f.read(8), "big")
            elif length == 0:
                length = size - start
            if length < f.tell() - start or start + length > size:
                return False
            if length > f.tell() - start:
                found.add(block[4:])
            f.seek(start + length)
    return {b"ftyp", b"moov", b"mdat"} <= found


def _download(url, path):
    tmp = path.with_name(uuid4().hex + ".part")
    try:
        for _ in range(5):
            link = _https(url)
            conn = _public_connection(link.hostname)
            try:
                target = (link.path or "/") + (("?" + link.query) if link.query else "")
                conn.request("GET", target)
                with conn.getresponse() as res:
                    if res.status in (301, 302, 303, 307, 308) and res.getheader("Location"):
                        url = urljoin(url, res.getheader("Location"))
                        continue
                    if res.status != 200:
                        raise KieError("При скачивании получен отказ.")
                    length = res.getheader("Content-Length")
                    with tmp.open("xb") as file:
                        while block := res.read(1024 * 1024):
                            file.write(block)
                    if length is not None and tmp.stat().st_size != int(length):
                        raise KieError("Копия результата неполная.")
                    if not _mp4(tmp):
                        raise KieError("Результат не прошёл проверку MP4.")
                    tmp.replace(path)
                    return
            finally:
                conn.close()
        raise KieError("Слишком много перенаправлений.")
    finally:
        tmp.unlink(missing_ok=True)


def _status(record):
    if not isinstance(record, dict) or not isinstance(record.get("state"), str):
        raise KieError("Ответ KIE не содержит статуса.")
    state = _STATES.get(record["state"].lower())
    if not state:
        raise KieError("Неизвестный статус KIE. Проверьте историю задачи.")
    safe = {"state": state}
    progress = record.get("progress")
    if isinstance(progress, str):
        progress = progress.removesuffix("%")
    progress = _number(progress)
    if progress is not None and progress <= 100:
        safe["progress"] = progress
    credits = _number(record.get("creditsConsumed", record.get("consumeCredits")))
    if credits is not None:
        safe["credits"] = credits
    return safe


@_local_errors
def fetch(key: str, run_dir: Path, wait: float = 0) -> dict:
    """Один опрос или ожидание до wait секунд. Новых заданий не создаёт."""
    delay = _number(wait)
    if delay is None:
        raise ValueError("Время ожидания задаётся неотрицательным числом секунд.")
    folder = Path(run_dir)
    target, status = folder / "result.mp4", folder / "status.json"
    if target.exists():
        if not _mp4(target):
            raise KieError("Сохранённый файл повреждён. Переместите его перед новым fetch.")
        # Если процесс прервали между установкой MP4 и обновлением статуса,
        # восстанавливаем успешное завершение без повторного сетевого запроса.
        try:
            cached = json.loads(status.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, RecursionError):
            cached = None
        if isinstance(cached, dict) and cached.get("state") == "success":
            return _status({"state": "success", "progress": cached.get("progress"),
                            "creditsConsumed": cached.get("credits")})
        saved = {"state": "success"}
        _write(status, saved)
        return saved
    _key(key)
    try:
        data = json.loads((folder / "task.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        raise KieError("Нужен task.json. Проверьте историю KIE перед повторной отправкой.") from None
    job_id = _id(data, key)
    end = time.monotonic() + delay
    while True:
        record = _call(key, _API, "/api/v1/jobs/recordInfo?taskId=" + job_id)
        safe = _status(record)
        if safe["state"] == "success":
            try:
                output = record["resultJson"]
                if isinstance(output, str):
                    output = json.loads(output)
                links = output["resultUrls"]
                if not isinstance(links, list):
                    raise ValueError
                _download(links[0], target)
            except (KieError, http.client.HTTPException, OSError, LookupError,
                    ValueError, TypeError, RecursionError):
                _write(status, {"state": "download_failed"})
                raise KieError("Результат не скачан. Повторите fetch для этой же задачи.") from None
        _write(status, safe)
        remaining = end - time.monotonic()
        if safe["state"] in ("success", "fail") or remaining <= 0:
            return safe
        time.sleep(min(10.0, remaining))

