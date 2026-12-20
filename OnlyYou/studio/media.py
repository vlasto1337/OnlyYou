"""Local, frame-preserving reference preparation and checked MP4 assembly."""
from __future__ import annotations

import hashlib
import itertools
import json
import os
import struct
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

if __package__:
    from .runtime import ffpaths
else:
    from runtime import ffpaths

RATE = 24
MIN_FRAMES, MAX_FRAMES, MAX_BYTES = 48, 1080, 100_000_000


def _check(test, reason):
    if not test:
        raise RuntimeError(reason)


def _run(*args):
    env = {k:v for k,v in os.environ.items() if k.upper() not in ("KIE_API_KEY", "FFREPORT")}
    p = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, env=env)
    if p.returncode:
        # Do not echo the full command line (it includes user paths).
        last = p.stderr.decode("utf-8", "replace").strip().splitlines()
        reason = last[0][:250] if last else str(p.returncode)
        raise RuntimeError(f"Ошибка {Path(args[0]).stem}. {reason}")
    return p.stdout


def _digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _save(path, value):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
    try:
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def _inspect(path, packets=False):
    path = Path(path).resolve()
    _check(path.is_file(), "Видеофайл не найден.")
    options = []
    if packets:
        options = ["-show_packets", "-show_entries",
                   "packet=stream_index,pts,dts,duration,size,pos,flags,data_hash:packet_side_data",
                   "-show_data_hash", "sha256"]
    return json.loads(_run(ffpaths()[1], "-v", "error", "-protocol_whitelist", "file",
                           "-show_streams", "-show_format", *options, "-of", "json", path))


def _streams(info, kind):
    return [s for s in info["streams"] if s["codec_type"] == kind
            and not s.get("disposition", {}).get("attached_pic")]


def _summary(info):
    video, audio = _streams(info, "video"), _streams(info, "audio")
    _check(len(video) == 1, "Нужна ровно одна видеодорожка.")
    v = video[0]
    rot = next((int(item["rotation"]) for item in v.get("side_data_list", []) if "rotation" in item), 0)
    _check(rot % 90 == 0, "Поддерживается поворот только на 0°, 90°, 180° или 270°.")
    w, h = v["width"], v["height"]
    if rot % 180:
        w, h = h, w
    fps = v.get("avg_frame_rate")
    if fps in ("0/0", "0/1", None):
        fps = v.get("r_frame_rate")
    _check(fps and fps not in ("0/0", "0/1"), "Не удалось определить частоту кадров.")
    frames = int(v.get("nb_frames") or 0)
    _check(frames > 0, "В файле нет таблицы кадров. Нужен обычный MP4 или MOV без фрагментации.")
    duration = float(v.get("duration") or frames / Fraction(fps))
    return dict(width=w, height=h, fps=float(Fraction(fps)), fps_ratio=fps, frames=frames,
                duration=duration, container_duration=float(info["format"].get("duration", duration)),
                time_base=v["time_base"], rotation=rot, has_audio=bool(audio),
                video_codec=v.get("codec_name"), audio_codec=audio[0].get("codec_name") if audio else None,
                bytes=int(info["format"]["size"]))


def probe(src: Path) -> dict:
    """Summarize a local file; dimensions are after display rotation."""
    return _summary(_inspect(src))


def _packets(info, kind):
    index = _streams(info, kind)[0]["index"]
    return [p for p in info["packets"] if p["stream_index"] == index]


def _timeline(info):
    v = _streams(info, "video")[0]
    packets = _packets(info, "video")
    _check(len(packets) == int(v["nb_frames"]) and all("pts" in p for p in packets)
           and "duration_ts" in v and Fraction(v["time_base"]).numerator == 1,
           "Нужны полные временные метки видеокадров.")
    pts = sorted(p["pts"] for p in packets)
    _check(pts[0] == 0, "Поддерживается видео, у которого первый кадр начинается с нуля.")
    lengths = [b-a for a, b in zip(pts, pts[1:] + [v["duration_ts"]])]
    _check(min(lengths) > 0, "Есть повторяющиеся или отрицательные метки времени видео.")
    return pts, lengths


def _dimension(w, h, minimum=False):
    short = min(w, h)
    scale = max(1., 1080 / short) if minimum else min(1., 1080 / short)
    # Avoid very small reference files for low-resolution inputs.
    if not minimum:
        scale = max(scale, 480 / short)
    rounded = tuple(2 * round(x * scale / 2) for x in (w, h))
    if minimum:
        return tuple(max(x + x % 2, out) for x, out in zip((w, h), rounded))
    return rounded


def _encode(src, dst, width, height, count, pad=0, final=False, clock=12288, movie=1000, rate="24"):
    # setpts assigns one exposure to every decoded input frame. fps=24 filtering
    # would silently merge or duplicate frames at non-native playback speeds.
    interval = 1 / Fraction(rate)
    vf = (f"trim=end_frame={count},settb={interval},setpts=N,"
          f"scale={width}:{height}:flags=lanczos,setsar=1,format=yuv420p")
    # The private sentinel gives fps a precise EOF even when the last input
    # packet was unusually short. At this point each exposure already has a
    # distinct, consecutive timestamp; fps only normalizes frame durations.
    vf += (f",tpad=stop_mode=clone:stop={pad+1},settb={interval},setpts=N,"
           f"fps=fps={rate}:start_time=0:round=near")
    limits = []
    if not final:
        cap = int((MAX_BYTES * 8 * .90) / ((count+pad)/RATE + 1))
        limits = ["-maxrate", str(cap), "-bufsize", str(cap)]
    _run(ffpaths()[0], "-v", "error", "-xerror", "-nostdin", "-y", "-protocol_whitelist", "file",
         "-threads", "4", "-filter_threads", "3", "-i", src, "-map", "0:V:0", "-map_metadata", "-1",
         "-map_chapters", "-1", "-an", "-sn", "-dn", "-vf", vf,
         "-fps_mode", "passthrough", "-frames:v", str(count+pad), "-c:v", "libx264",
         "-threads", "4", "-preset", "veryfast", "-crf", "16" if final else "17",
         "-bf", "0" if final else "3", *limits, "-fflags", "+bitexact", "-movflags", "+faststart",
         "-video_track_timescale", str(clock), "-movie_timescale", str(movie), dst)


def _source(src):
    _check(src.suffix.lower() in (".mp4", ".mov"), "Для исходника используйте MP4 или MOV.")
    info = _inspect(src)
    m = _summary(info)
    n = m["frames"]
    _check(2 <= n <= MAX_FRAMES, f"В исходнике {n} кадров. Для одного задания нужно 2–1080 "
           "кадров при переносе всех экспозиций на 24 кадра/с. Длинное видео разделите на сцены.")
    v = _streams(info, "video")[0]
    _check(v.get("sample_aspect_ratio") in (None, "0:1", "1:1", "N/A"), "Нужны квадратные пиксели.")
    _check(v.get("color_transfer") not in ("smpte2084", "arib-std-b67"),
           "Для этой сборки сначала подготовьте SDR-копию видео.")
    _check(len(_streams(info, "audio")) <= 1, "В файле несколько аудиодорожек. Сначала выберите одну.")
    _check(m["audio_codec"] in (None, "aac", "alac", "mp3", "ac3", "eac3", "opus"),
           "Звук в этом файле нельзя перенести в MP4 этой сборкой. "
           "Подготовьте исходник со звуком AAC или без звука до запуска генерации.")
    _check(1/3 <= m["width"]/m["height"] <= 3,
           "Для этой сборки нужны пропорции кадра от 1:3 до 3:1.")
    data = _inspect(src, True)
    _, lengths = _timeline(data)
    head = _moov(src)
    _clock(head)
    _track(head, b"vide")
    if m["has_audio"]:
        _audio_index(head, data)
    return m, data, head, lengths


def prepare(src: Path, work: Path) -> dict:
    """Generate silent scene.mp4 and a path-free media.json before any upload."""
    src, work = Path(src).resolve(), Path(work).resolve()
    scene = work / "scene.mp4"
    _check(src != scene, "Выберите отдельную рабочую папку, чтобы сохранить исходник.")
    m, _, _, lengths = _source(src)
    n, warnings = m["frames"], []
    pad = min(MAX_FRAMES, max(MIN_FRAMES, n+6)) - n
    if n < MIN_FRAMES:
        warnings.append(f"В исходнике {n} кадров. Для минимума 2 с при 24 кадрах/с "
                        f"с запасом конец продлён на {pad} кадров. В итог они не попадут.")
    elif pad < 6:
        warnings.append(f"Для соблюдения лимита 45 с оставлено {pad} резервных кадров вместо 6.")
    w, h = _dimension(m["width"], m["height"])
    ow, oh = _dimension(m["width"], m["height"], minimum=True)
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as folder:
        tmp = Path(folder) / "reference.mp4"
        _encode(src, tmp, w, h, n, pad)
        proxy = probe(tmp)
        _check(proxy["frames"] == n+pad and proxy["fps"] == RATE and not proxy["has_audio"]
               and (proxy["width"], proxy["height"]) == (w, h) and 2 <= proxy["duration"] <= 45,
               "Ошибка подготовки. Не совпали число кадров, размеры или частота немой копии.")
        _check(proxy["bytes"] < MAX_BYTES, "Немая копия превышает 100 МБ. Разделите сцену.")
        plan = dict(source=m, scene=proxy, pad_frames=pad, output_width=ow, output_height=oh,
                    source_sha256=_digest(src), scene_sha256=_digest(tmp),
                    variable_frame_intervals=len(set(lengths)) > 1, warnings=warnings)
        os.replace(tmp, scene)
        _save(work / "media.json", plan)
    return plan


# MP4 timing. FFmpeg's normal "-c:a copy" remux can shorten edit lists by
# AAC priming. Reuse the complete sound track and only relocate its chunks.
def _uint(buf, start, n=4):
    return int.from_bytes(buf[start:start+n], "big")


def _word(v, n=4):
    _check(0 <= v < 1 << (8*n), "Размер или длительность превышает границы таблицы MP4.")
    return int(v).to_bytes(n, "big")


def _box(tag, payload):
    return _word(len(payload)+8) + tag + payload


def _children(parent):
    i = 8
    while i < len(parent):
        size = _uint(parent, i)
        _check(8 <= size <= len(parent)-i, "Неподдерживаемая структура MP4.")
        yield parent[i+4:i+8], parent[i:i+size]
        i += size


def _get(box, *path):
    for tag in path:
        box = next((b for t,b in _children(box) if t == tag), None)
        _check(box is not None, f"Отсутствует таблица MP4 {tag.decode('ascii')}.")
    return box


def _moov(path):
    length = path.stat().st_size
    with path.open("rb") as f:
        while f.tell()+8 <= length:
            n, tag = struct.unpack(">I4s", f.read(8))
            ext = 16 if n == 1 else 8
            if ext == 16:
                n = _uint(f.read(8), 0, 8)
            _check(ext <= n <= length-f.tell()+ext, "Повреждён заголовок MP4/MOV.")
            if tag == b"moov":
                _check(n < 64*1024**2, "Слишком большая таблица MP4.")
                head = _box(tag, f.read(n-ext))
                _check(not any(t == b"mvex" for t,_ in _children(head)),
                       "Сначала сохраните нефрагментированный MP4.")
                return head
            f.seek(n-ext, 1)
    raise RuntimeError("В исходнике не найден заголовок MP4/MOV.")


def _track(head, kind):
    tr = [x for t,x in _children(head) if t == b"trak"
          and _get(x,b"mdia",b"hdlr")[16:20] == kind]
    _check(len(tr) == 1, "Нужна одна основная дорожка каждого типа без дополнительных видеотреков.")
    return tr[0]


def _clock(head):
    mv = _get(head, b"mvhd")
    scale = _uint(mv, 20 + 8*mv[8])
    _check(0 < scale <= 2_147_483_647, "Некорректная шкала времени MP4.")
    return scale


def _audio_index(head, info):
    track = _track(head, b"soun")
    stbl = _get(track,b"mdia",b"minf",b"stbl")
    table = next((b for t,b in _children(stbl) if t in (b"stco", b"co64")), None)
    _check(table is not None, "Нет таблицы звуковых блоков MP4.")
    fmt = ">Q" if table[4:8] == b"co64" else ">I"
    offsets = [i for i, in struct.iter_unpack(fmt, table[16:])]
    audio = _packets(info, "audio")
    _check(offsets and audio and all("pos" in p and "data_hash" in p and "dts" in p for p in audio),
           "Не удалось получить все звуковые пакеты.")
    chunks = []
    for p in audio:
        i = len(chunks)
        pos = int(p["pos"])
        if i < len(offsets) and pos == offsets[i]:
            chunks.append([pos, 0, p["dts"]])
        _check(chunks and pos == sum(chunks[-1][:2]),
               "В MP4 нестандартные звуковые блоки. Подготовьте обычный MP4 с одной дорожкой AAC.")
        chunks[-1][1] += int(p["size"])
    _check(len(chunks) == len(offsets) and len(audio) == _uint(_get(stbl,b"stsz"),16),
           "Аудиоредактирование этого контейнера скрывает пакеты. Нужен обычный MP4 с AAC.")
    return track, table, chunks


def _rebuild(box, replacements):
    tag = box[4:8]
    if tag in replacements:
        return replacements[tag]
    if tag in (b"trak", b"mdia", b"minf", b"stbl", b"edts"):
        return _box(tag, b"".join(_rebuild(child, replacements) for _,child in _children(box)))
    return box


def _with_duration(box, offset, ticks):
    size = 8 if box[8] else 4
    return box[:offset] + _word(ticks, size) + box[offset+size:]


def _picture_track(original, encoded, durations):
    ref = _get(_track(original,b"vide"),b"tkhd")
    tk = _get(encoded,b"tkhd")
    tk_id = 20 + 8*tk[8]
    ref_id = 20 + 8*ref[8]
    movie_length = _uint(ref,ref_id+8,8 if ref[8] else 4)
    tk = tk[:tk_id] + ref[ref_id:ref_id+4] + tk[tk_id+4:]
    md = _get(encoded,b"mdia",b"mdhd")
    el = _get(encoded,b"edts",b"elst")
    _check(_uint(el,12) == 1 and _uint(el,24 if el[8] else 20,8 if el[8] else 4) == 0,
           "Неподдерживаемый список монтажных интервалов.")
    runs = [struct.pack(">II",len(list(g)),d) for d,g in itertools.groupby(durations)]
    replace = {
        b"tkhd": _with_duration(tk,tk_id+8,movie_length),
        b"mdhd": _with_duration(md,24+8*md[8],sum(durations)),
        b"elst": _with_duration(el,16,movie_length),
        b"stts": _box(b"stts", bytes(4)+_word(len(runs))+b"".join(runs)),
        b"stsc": _box(b"stsc", struct.pack(">5I",0,1,1,1,1)),
        b"stco": _box(b"stco", bytes(4)+_word(len(durations))+bytes(4*len(durations))),
    }
    return _rebuild(encoded,replace)


def _assemble(src, source, head, durations, picture, dst):
    prepared = _inspect(picture, True)
    newv = _track(_moov(picture),b"vide")
    vt = _picture_track(head,newv,durations)
    old_packets = _packets(source,"video")
    ordered = sorted(p["pts"] for p in old_packets)
    vpackets = _packets(prepared,"video")
    _check(len(vpackets)==len(ordered) and all(p["pts"]==p["dts"] for p in vpackets),
           "Не удалось сохранить все кадры в порядке показа.")
    base = Fraction(_streams(source,"video")[0]["time_base"])
    chunks = [(ordered[i]*base,0,i,int(p["pos"]),int(p["size"])) for i,p in enumerate(vpackets)]
    at, aud = b"", []
    if _streams(source,"audio"):
        at, table, aud = _audio_index(head,source)
        abase = Fraction(_streams(source,"audio")[0]["time_base"])
        chunks += [(dts*abase,1,i,pos,size) for i,(pos,size,dts) in enumerate(aud)]
    ftyp = _box(b"ftyp", b"isom\x00\x00\x02\x00isomiso2avc1mp41")
    mh = _get(head,b"mvhd")
    ordered_chunks = sorted(chunks)
    start = len(ftyp)+8+len(mh)+len(vt)+len(at)+8
    positions = [[0]*len(vpackets), [0]*len(aud)]
    cursor = start
    for _, kind, i, pos, size in ordered_chunks:
        positions[kind][i] = cursor
        cursor += size
    _check(cursor < 2**32, "Для сборки нужен MP4 меньше 4 ГБ.")
    vt = _rebuild(vt, {b"stco":_box(b"stco",bytes(4)+_word(len(vpackets))+
                                 b"".join(_word(p) for p in positions[0]))})
    if at:
        tag = table[4:8]
        block = table[:16] + b"".join(_word(p, 8 if tag == b"co64" else 4) for p in positions[1])
        at = _rebuild(at, {tag:block})
    with dst.open("wb") as out, picture.open("rb") as video, src.open("rb") as audio:
        out.write(ftyp + _box(b"moov",mh+vt+at) + _word(cursor-start+8) + b"mdat")
        _check(out.tell() == start, "Изменился размер заголовка MP4.")
        for _,kind,_,pos,size in ordered_chunks:
            f = audio if kind else video
            f.seek(pos)
            buf = f.read(size)
            _check(len(buf) == size, "Ошибка чтения данных видео или звука.")
            out.write(buf)
    return [p["data_hash"] for p in vpackets]


def _audio_sha(path):
    return _run(ffpaths()[0], "-v", "error", "-xerror", "-protocol_whitelist", "file",
                "-i", path, "-map", "0:a:0", "-c:a", "copy", "-f", "hash", "-hash", "sha256", "-"
                ).decode().strip().split("=")[-1]


def _verify(src, before, movie, video_hashes, expected_size):
    after = _inspect(movie, True)
    summary = _summary(after)
    _check((summary["width"],summary["height"]) == expected_size, "Не совпали размеры результата.")
    _check(_timeline(before)==_timeline(after) and
           _summary(before)["time_base"]==summary["time_base"] and
           abs(_summary(before)["container_duration"]-summary["container_duration"]) < .0000011,
           "Временные метки или длительность результата отличаются от исходника. Экспорт остановлен.")
    _check([p["data_hash"] for p in _packets(after,"video")] == video_hashes,
           "При сборке изменился видеопоток.")
    report = dict(output=summary, timing_verified=True, audio_verified=None,
                  audio_packets=0, audio_sha256=None)
    _check(summary["has_audio"] == bool(_streams(before,"audio")), "Не совпало наличие аудиодорожки.")
    if summary["has_audio"]:
        def payload(info):
            return [{k:v for k,v in p.items() if k not in ("pos","stream_index")}
                    for p in _packets(info,"audio")]
        old, new = payload(before), payload(after)
        _check(old == new and all(p.get("data_hash") for p in new),
               "Отличаются SHA-256 аудиопакетов, метки времени или отступы декодера.")
        left, right = (_streams(doc,"audio")[0] for doc in (before,after))
        keys = ("codec_name","profile","sample_rate","channels","channel_layout","time_base",
                "start_pts","duration_ts","extradata_hash","initial_padding")
        _check(all(left.get(k)==right.get(k) for k in keys), "Изменились параметры аудиодорожки.")
        sha = _audio_sha(movie)
        _check(sha == _audio_sha(src), "Не совпала сумма SHA-256 звуковой дорожки.")
        report.update(audio_verified=True, audio_packets=len(old), audio_sha256=sha,
                      audio_packet_hashes_verified=True, audio_timestamps_verified=True)
    _run(ffpaths()[0], "-v", "error", "-xerror", "-protocol_whitelist", "file",
         "-threads","4", "-i",movie,"-f","null","-")
    return report


def finish(src: Path, generated: Path, work: Path, out: Path) -> dict:
    """Drop reserve exposures, restore the original presentation schedule and verify audio."""
    src, generated, work, out = (Path(p).resolve() for p in (src, generated, work, out))
    _check(out.suffix.lower()==".mp4" and out not in (src, generated, work/"scene.mp4"),
           "Для результата выберите отдельный файл MP4.")
    _check((work/"media.json").is_file(), "Сначала выполните prepare для этой сцены.")
    _check(src.is_file(), "Не найден исходный файл с дорожкой звука.")
    plan = json.loads((work/"media.json").read_text(encoding="utf-8-sig"))
    _check(plan.get("source_sha256")==_digest(src), "Исходник не совпадает с файлом из prepare.")
    m, data, head, lengths = _source(src)
    w, h = _dimension(m["width"], m["height"], minimum=True)
    g = probe(generated)
    n = m["frames"]
    _check(g["frames"] >= n, f"Дубль содержит {g['frames']} кадров, нужно хотя бы {n}. "
           "Нельзя восстановить недостающие кадры без изменения движения.")
    _check(abs(g["fps"]-RATE) < .05, "Ожидается дубль 24 кадра/с с одной экспозицией на исходный кадр.")
    _check(abs((g["width"]/g["height"])/(w/h)-1)<.025,
           "Пропорции дубля изменились больше чем на 2,5 %. Проверьте кадрирование.")
    warnings = list(plan.get("warnings", []))
    if g["frames"] != n+plan["pad_frames"]:
        warnings.append(f"В дубле {g['frames']} кадров, в сцене {n+plan['pad_frames']}. "
                        f"Использованы первые {n}. Проверьте совпадение движения.")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        picture, final = Path(tmp)/"video.mp4", Path(tmp)/"checked.mp4"
        clock = Fraction(m["time_base"]).denominator
        _encode(generated, picture, w, h, n, final=True, clock=clock, movie=_clock(head),
                rate=m["fps_ratio"])
        hashes = _assemble(src,data,head,lengths,picture,final)
        report = _verify(src,data,final,hashes,(w,h))
        report.update(report=out.stem+".verification.json", warnings=warnings,
                      trimmed_frames=g["frames"]-n, output_sha256=_digest(final))
        os.replace(final,out)
    _save(work/report["report"],report)
    _save(work/"verification.json",report)
    return report
