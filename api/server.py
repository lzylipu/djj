import random, os, httpx, subprocess, asyncio, json, re, time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse
from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from .auth import resolve_token, is_remote_token, get_remote_info, register_remote
from .config import CFG
from .scanner import (
    get_random, get_random_any, get_source_list, get_name, get_stats, scan_all,
    is_remote_source, is_group_source, get_remote_url, get_remote_meta,
    pick_source_from_group, report_source_fail, report_source_ok, get_group_list,
    add_source, remove_source, reload_sources,
)
from fastapi import Request
from fastapi.responses import PlainTextResponse

@asynccontextmanager
async def lifespan(app: FastAPI):
    scan_all()
    stats = get_stats()
    print(f"[djj] Ready: {stats['local_total']} local, {stats['remote_count']} remote, {stats['group_count']} group")
    yield
    await http_client.aclose()


app = FastAPI(title="DJJ", docs_url=None, redoc_url=None, lifespan=lifespan)
WEB_DIR = Path(__file__).parent.parent / "web"
http_client = httpx.AsyncClient(timeout=30.0, follow_redirects=True)

# /api/random 整次请求里网络源的总时间预算(秒):组内多个慢源串行时不会拖到近两分钟。
RANDOM_TOTAL_TIMEOUT = 12.0

# 前端构件的版本标记：反代后面「到底是新页面还是旧页面」用这一个值就能判定。
UI_BUILD = "2026-12-07-r3"


@app.middleware("http")
async def _no_stale_ui(request: Request, call_next):
    """前端资源一律协商缓存：手机浏览器/内置 WebView 缓存 index.html 很激进，
    旧页面会让布局修复看起来「没生效」。"""
    resp = await call_next(request)
    p = request.url.path
    if p == "/" or p.startswith(("/css/", "/js/", "/img/")):
        resp.headers["Cache-Control"] = "no-cache, max-age=0, must-revalidate"
        resp.headers["X-DJJ-Build"] = UI_BUILD
    return resp


@app.get("/__diag")
async def diag(request: Request):
    """反代排障用：原样吐出本次请求收到的头部，以及静态目录挂载情况。

    直接访问 IP:端口 和通过域名反代各打开一次，对比输出即可定位
    「反代改了 Host / 剥了路径前缀 / 没转发资源」中的哪一种。
    """
    hdrs = {k.lower(): v for k, v in request.headers.items()}
    keep = {k: hdrs.get(k) for k in (
        "host", "x-forwarded-host", "x-forwarded-proto", "x-forwarded-for",
        "x-forwarded-prefix", "x-real-ip", "x-original-uri", "referer",
        "user-agent", "accept-language",
    ) if hdrs.get(k)}
    subs = {s: (WEB_DIR / s).is_dir() for s in ("css", "img", "js")}
    return JSONResponse({
        "build": UI_BUILD,
        "path": request.url.path,
        "query": str(request.url.query),
        "client": request.client.host if request.client else None,
        "scheme": request.url.scheme,
        "headers": keep,
        "static_dirs": subs,
        "web_dir": str(WEB_DIR),
    })


def _dig(obj, dotpath):
    """按 dot path 取嵌套字段: data.video -> obj['data']['video']"""
    cur = obj
    for k in dotpath.split("."):
        if cur is None:
            return ""
        if isinstance(cur, dict):
            cur = cur.get(k)
        elif isinstance(cur, list):
            try:
                cur = cur[int(k)]
            except Exception:
                return ""
        else:
            return ""
    return cur or ""


def _extract_json_video_url(data, json_path=""):
    """从 JSON 取视频 URL,优先 json_path 配置,否则走老兼容多 key"""
    if json_path:
        v = _dig(data, json_path)
        if isinstance(v, str) and v:
            return v
        if isinstance(v, dict):
            return v.get("url") or v.get("video_url") or v.get("link") or ""
    # 老兼容: video_url / url / data.url / data.link / data.video
    if not isinstance(data, dict):
        return ""
    return (data.get("video_url") or data.get("url")
            or (data.get("data", {}) or {}).get("url", "")
            or (data.get("data", {}) or {}).get("link", "")
            or (data.get("data", {}) or {}).get("video", ""))


def _extract_json_name(data, json_path=""):
    n = data.get("name") if isinstance(data, dict) else ""
    if not n and isinstance(data, dict):
        n = data.get("title") or (data.get("data", {}) or {}).get("title", "")
    return n or "unknown"


def _abs_url(url, base):
    if not url:
        return ""
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        p = urlparse(str(base))
        return f"{p.scheme}://{p.netloc}{url}"
    if url.startswith("./"):
        # 相对当前路径,取 base 的目录拼
        p = urlparse(str(base))
        base_dir = str(p.path).rsplit("/", 1)[0]
        return f"{p.scheme}://{p.netloc}{base_dir}/{url[2:]}"
    if not (url.startswith("http://") or url.startswith("https://")):
        # 既不是绝对URL也不是根/相对路径,补 base 的 scheme://netloc + path + url
        p = urlparse(str(base))
        if p.netloc:
            return f"{p.scheme}://{p.netloc}/{url.lstrip('/')}"
    return url


def _domain_root(url):
    """从 URL 提取二级域名根,如 https://api.yujn.cn/x -> yujn.cn
    纯 stdlib 实现:
    - api.yujn.cn  -> yujn.cn
    - www.lcc8.com -> lcc8.com
    - xjj.nxux.cn  -> nxux.cn
    - v.api.aa1.cn -> aa1.cn
    - yx520.ltd    -> yx520.ltd(只剩两段时直接返回)
    对 .com.cn/.co.uk 这类三段 TLD 处理不完美,但国内小姐姐 API 站
    域名基本是 *.cn/*.com/*.ltd/*.net 两段 TLD,够用.
    """
    try:
        host = (urlparse(url or "").hostname or "").lower()
    except Exception:
        return ""
    if not host:
        return ""
    parts = host.split(".")
    if len(parts) <= 2:
        # 已经是 root,如 yx520.ltd / yujn.cn
        return host
    # 去 api./www./v./xjj. 这种子域前缀,保留最后两段
    return ".".join(parts[-2:])


def _display_name(raw_name, src_url):
    """统一显示名规则: 直接返回源URL的二级域名根
    - api.yujn.cn  -> yujn.cn
    - www.lcc8.com -> lcc8.com
    - xjj.nxux.cn  -> nxux.cn
    - v.api.aa1.cn -> aa1.cn
    前端 <span id="vidNamePC"> 就显示这个域名,不显示源名.
    本地源不走这里(走 scanner._name_index 的 f.stem).
    域名取不到就返回 '网络视频' 兜底.
    """
    dom = _domain_root(src_url or "")
    return dom or "网络视频"


async def _fetch_one_source(name, meta):
    """对单个远程源做一次取视频尝试,返回 {token,name,remote} 或 None.
    兼容: 302 Location / JSON / 直接 mp4 流 / HTML 内嵌 video src.
    受 meta['mode'] 约束:'302' 'json' 'html' 'mp4' 'auto'(默认).
    返回的 name 统一为 源URL的二级域名根,前端一眼能看出视频出处.
    仅在失败时打 WARN 日志,成功路径不打日志.
    """
    url = meta.get("url", "")
    mode = meta.get("mode", "auto")
    json_path = meta.get("json_path", "")
    if not url:
        return None
    disp = _display_name(name, url)
    try:
        follow = mode in ("json", "html")
        resp = await http_client.get(url, timeout=6.0, follow_redirects=follow)

        # 302/301 跳转
        if resp.status_code in (301, 302, 303, 307, 308):
            loc = resp.headers.get("location", "")
            if loc:
                vu = _abs_url(loc, url)
                token = register_remote(vu, disp)
                return {"token": token, "name": disp, "remote": True}
            print(f"[WARN] source='{name}' 302 but no Location header", flush=True)
            return None

        resp.raise_for_status()
        ct = (resp.headers.get("content-type") or "").lower()

        # ---- HLS / m3u8 流: 需要 ffmpeg 转码成 mp4 才能给原生 <video> 播 ----
        # 匹配: mode=auto + content-type 含 mpegurl, 或 mode=m3u8, 或 URL 以 .m3u8 结尾
        url_lower = url.lower()
        is_hls = (mode == "m3u8") or ("mpegurl" in ct) or url_lower.endswith(".m3u8")
        if is_hls:
            # HLS 播放列表里的分片是相对 URL, 必须记录主 m3u8 地址(ffmpeg 会自己拉分片)
            if mode == "m3u8":
                hls_url = url  # 用户给的原始 m3u8 地址
            else:
                hls_url = str(resp.url)  # auto: 重定向后最终 m3u8 地址
            token = register_remote(hls_url, disp, is_m3u8=True)
            return {"token": token, "name": disp, "remote": True}

        # 直接 mp4 流(资源网有时直接吐 mp4) 或 mode=mp4
        if mode == "mp4" or "video" in ct or "octet-stream" in ct:
            vu = str(resp.url)
            token = register_remote(vu, disp)
            return {"token": token, "name": disp, "remote": True}

        # JSON
        if mode == "json" or (mode == "auto" and "json" in ct):
            try:
                data = resp.json()
            except Exception:
                data = None
            if data is not None:
                vu = _extract_json_video_url(data, json_path)
                if vu:
                    final_url = _abs_url(vu, str(resp.url))
                    token = register_remote(final_url, disp)
                    return {"token": token, "name": disp, "remote": True}
                print(f"[WARN] source='{name}' json_path='{json_path}' extraction FAILED", flush=True)
                return None

        # mode=text_url: body 是纯文本 URL(diskgirl 返回 cdntube2.b-cdn.net/xxx.mp4)
        if mode == "text_url" or (mode == "auto" and ct.startswith("text/plain")):
            body = (resp.text or "").strip()
            line = body.splitlines()[0].strip() if body else ""
            if line and ("http://" in line or "https://" in line):
                token = register_remote(line, disp)
                return {"token": token, "name": disp, "remote": True}
            print(f"[WARN] source='{name}' text_url body has no valid URL", flush=True)
            return None

        # HTML 内嵌 video src
        if mode == "html" or mode == "auto":
            html = resp.text
            for pat in [r'src="([^"]*\.mp4[^"]*)"', r"src='([^']*\.mp4[^']*)'",
                        r'src="([^"]*video\.php[^"]*)"', r"src='([^']*video\.php[^']*)'"]:
                srcs = re.findall(pat, html)
                if srcs:
                    vu = _abs_url(srcs[0], str(resp.url))
                    token = register_remote(vu, disp)
                    return {"token": token, "name": disp, "remote": True}
            print(f"[WARN] source='{name}' html mode: no <video src> matched", flush=True)
            return None

        print(f"[WARN] source='{name}' mode={mode} ct={ct[:40]} - no matching branch (fallthrough)", flush=True)
        return None
    except httpx.TimeoutException:
        print(f"[WARN] source='{name}' TIMEOUT (>6000ms)", flush=True)
        return None
    except httpx.HTTPError as he:
        print(f"[WARN] source='{name}' HTTPError {type(he).__name__}: {he}", flush=True)
        return None
    except Exception as e:
        print(f"[WARN] source='{name}' EXCEPTION {type(e).__name__}: {e}", flush=True)
        return None


async def _fetch_with_budget(name, meta, deadline):
    """在总预算截止前尝试单个源;返回 (result, budget_hit).
    budget_hit=True 表示这次取消是因为整次请求的总预算用完,不是源本身超时。"""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return None, True
    try:
        return await asyncio.wait_for(_fetch_one_source(name, meta), timeout=remaining), False
    except asyncio.TimeoutError:
        print(f"[WARN] source='{name}' cancelled: random total budget exhausted", flush=True)
        return None, True


async def _fetch_group(group, max_attempts=None, deadline=None):
    """聚合分发器: 从 group 内按权重随机选未熔断源,失败自动降级到下一个,直到成功或全部失败.
    仅在整组耗尽时打 1 行 ERROR 日志,中途不打.
    deadline 是整次 /api/random 的总截止时间,不传则用 RANDOM_TOTAL_TIMEOUT 兜底。
    """
    if deadline is None:
        deadline = time.monotonic() + RANDOM_TOTAL_TIMEOUT
    tried = set()
    total = 0
    t_start = time.time()
    while True:
        if time.monotonic() >= deadline:
            break
        name = pick_source_from_group(group, exclude=tried)
        if name is None:
            break
        tried.add(name)
        total += 1
        meta = get_remote_meta(name) or {}
        # 单源 retry
        result = None
        budget_hit = False
        for r_i in range(int(meta.get("retry", 1))):
            result, budget_hit = await _fetch_with_budget(name, meta, deadline)
            if result or budget_hit:
                break
        if result:
            report_source_ok(group, name)
            return result
        if budget_hit:
            # 总预算用尽不是源本身的过错,不记熔断,直接收手
            break
        report_source_fail(group, name)
        if max_attempts and total >= max_attempts:
            break
    dt = int((time.time() - t_start) * 1000)
    print(f"[ERROR] group='{group}' EXHAUSTED after {total} attempts ({dt}ms), tried={sorted(tried)}", flush=True)
    return None


@app.get("/api/random")
async def api_random(source: str | None = None):
    deadline = time.monotonic() + RANDOM_TOTAL_TIMEOUT
    # 1. 聚合组
    if source and is_group_source(source):
        result = await _fetch_group(source, deadline=deadline)
        if result:
            return result
        return JSONResponse({"error": "all group sources failed"}, status_code=502)

    # 2. 单独远程源(配置里没标 group)
    if source and is_remote_source(source):
        meta = get_remote_meta(source) or {}
        result, _ = await _fetch_with_budget(source, meta, deadline)
        if result:
            return result
        return JSONResponse({"error": "remote fetch failed"}, status_code=502)

    all_sources = get_source_list()  # 排序: 本地最前 -> 独立远程 -> 聚合组
    if source:
        # 指定本地源
        token = get_random(source)
        if token:
            nm = get_name(token)
            return {"token": token, "name": nm}
        return JSONResponse({"error": "no videos in source"}, status_code=404)

    # === 无 source 参数:本地始终优先 ===
    token = get_random_any()
    if token:
        nm = get_name(token)
        return {"token": token, "name": nm}

    # 2. 本地空 -> 用网络源
    group_names = [s for s in all_sources if is_group_source(s)]
    if group_names:
        chosen = random.choice(group_names)
        result = await _fetch_group(chosen, deadline=deadline)
        if result:
            return result
    # 3. 还不行 -> 试独立远程源
    remote_names = [s for s in all_sources if is_remote_source(s)]
    for rs in remote_names:
        if time.monotonic() >= deadline:
            break
        meta = get_remote_meta(rs) or {}
        result, budget_hit = await _fetch_with_budget(rs, meta, deadline)
        if result:
            return result
        if budget_hit:
            break

    return JSONResponse({"error": "no videos"}, status_code=404)


FFMPEG_PATH = "/usr/bin/ffmpeg"

async def _transcode_if_needed(file_path: str):
    """检测视频编码，非H.264则ffmpeg实时转码"""
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "quiet", "-print_format", "json",
            "-show_streams", "-select_streams", "v:0", file_path,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
        info = json.loads(stdout)
        codec = info.get("streams", [{}])[0].get("codec_name", "")
        if codec in ("h264", "hevc", "av1"):
            return None
        return codec
    except Exception:
        return None

async def _ffmpeg_stream(file_path: str):
    proc = await asyncio.create_subprocess_exec(
        FFMPEG_PATH, "-i", file_path,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "frag_keyframe+empty_moov",
        "-f", "mp4",
        "-",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    return proc


async def _stream_ffmpeg(proc):
    """按块输出视频；客户端断开或转码结束时，始终回收 ffmpeg。"""
    try:
        while True:
            chunk = await proc.stdout.read(64 * 1024)
            if not chunk:
                break
            yield chunk
    finally:
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=2)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
        else:
            await proc.wait()


@app.get("/api/play")
async def api_play(token: str):
    if is_remote_token(token):
        info = get_remote_info(token)
        if not info:
            return JSONResponse({"error": "invalid remote token"}, status_code=403)
        try:
            vid_url = info["url"]
            if not (vid_url.startswith("http://") or vid_url.startswith("https://")):
                return JSONResponse({"error": "invalid remote url in token"}, status_code=502)

            # HLS 源: 用 ffmpeg 把 m3u8 实时转成 fragmented mp4 流, 浏览器 <video> 才能播
            if info.get("is_m3u8"):
                ff = await asyncio.create_subprocess_exec(
                    FFMPEG_PATH, "-v", "error", "-i", vid_url,
                    "-preset", "veryfast", "-crf", "26",
                    "-c:a", "aac",
                    "-movflags", "frag_keyframe+empty_moov",
                    "-f", "mp4", "-",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                if ff.stdout is None:
                    return JSONResponse({"error": "ffmpeg stream unavailable"}, status_code=502)
                return StreamingResponse(
                    content=_stream_ffmpeg(ff),
                    media_type="video/mp4",
                    headers={"X-HLS-Transcoded": "1"},
                )

            sep = "&" if "?" in vid_url else "?"
            play_url = f"{vid_url}{sep}_t={random.random()}"
            resp = await http_client.get(play_url,
                timeout=httpx.Timeout(connect=1.5, read=1.5, write=5.0, pool=1.5),
                follow_redirects=True)
            resp.raise_for_status()
            ct = resp.headers.get("content-type", "").lower()
            content_type = "video/mp4" if not ct or ct == "application/octet-stream" else ct
            return StreamingResponse(
                content=resp.aiter_bytes(chunk_size=65536),
                media_type=content_type,
                headers={"Content-Length": resp.headers.get("content-length", "")},
            )
        except httpx.TimeoutException:
            return JSONResponse({"error": "remote video fetch timeout"}, status_code=502)
        except httpx.HTTPError:
            return JSONResponse({"error": "remote video fetch failed"}, status_code=502)

    file_path = resolve_token(token)
    if not file_path or not os.path.isfile(file_path):
        return JSONResponse({"error": "invalid token"}, status_code=403)

    codec = await _transcode_if_needed(file_path)
    if codec:
        proc = await _ffmpeg_stream(file_path)
        return StreamingResponse(
            content=_stream_ffmpeg(proc),
            media_type="video/mp4",
            headers={"X-Transcoded": codec},
        )

    path = Path(file_path)
    mime = {".mp4": "video/mp4", ".avi": "video/x-msvideo", ".mkv": "video/x-matroska",
            ".mov": "video/quicktime", ".webm": "video/webm", ".flv": "video/x-flv"}.get(path.suffix.lower(), "video/mp4")
    return FileResponse(file_path, media_type=mime)


@app.get("/api/sources")
async def api_sources():
    return {"sources": get_source_list(), "stats": get_stats()}


# ============================================================
# Admin API: 运行时增/删/重载源(用 X-DJJ-Secret 头校验)
# 服务器启动前在 config.yaml 里设 server.secret=xxx,调用方传相同值
# ============================================================

def _check_admin(request: Request):
    """校验 X-DJJ-Secret 头是否匹配 server.secret;不匹配返回 False"""
    if CFG.get("api_secret_generated"):
        return False  # 默认/示例值不开放管理
    expected = str(CFG.get("api_secret", ""))
    if not expected or expected == "change-me-to-random-string":
        return False  # 默认值不允许管理
    got = request.headers.get("X-DJJ-Secret", "")
    return got == expected


@app.post("/api/admin/sources")
async def admin_add_source(request: Request):
    """添加/替换一个远程源. body 是 dict:
    {name, url, group?, mode?, json_path?, weight?, retry?}
    同 name 已存在则整体替换.持久化回 config.yaml.
    """
    if not _check_admin(request):
        return JSONResponse({"error": "forbidden: invalid or missing X-DJJ-Secret"}, status_code=403)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    name = str(body.get("name", "")).strip()
    url = str(body.get("url", "")).strip()
    if not name or not url:
        return JSONResponse({"error": "name and url required"}, status_code=400)
    # 构造与 config.yaml 同 schema 的 entry
    entry: dict = {"name": name, "url": url}
    for opt in ("group", "mode", "json_path"):
        v = body.get(opt)
        if v is not None and str(v).strip():
            entry[opt] = str(v).strip()
    for opt in ("weight", "retry"):
        try:
            v = int(body.get(opt, 0))
            if v >= 1:
                entry[opt] = v
        except Exception:
            pass
    try:
        add_source(entry)
        return {"ok": True, "name": name, "sources": get_source_list(), "stats": get_stats()}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@app.delete("/api/admin/sources")
async def admin_del_source(request: Request, name: str):
    """按源名删除一个源(包括独立远程源或组内成员).?name=xxx"""
    if not _check_admin(request):
        return JSONResponse({"error": "forbidden: invalid or missing X-DJJ-Secret"}, status_code=403)
    name = (name or "").strip()
    if not name:
        return JSONResponse({"error": "name query param required"}, status_code=400)
    done = remove_source(name)
    return {"ok": done, "name": name, "sources": get_source_list(), "stats": get_stats()}


@app.post("/api/admin/reload")
async def admin_reload(request: Request):
    """重新从磁盘加载 config.yaml 重建索引(直接编辑挂载的 config.yaml 后调用)."""
    if not _check_admin(request):
        return JSONResponse({"error": "forbidden: invalid or missing X-DJJ-Secret"}, status_code=403)
    reload_sources()
    print("[djj] Admin reloaded config.yaml")
    return {"ok": True, "sources": get_source_list(), "stats": get_stats()}


@app.get("/", response_class=HTMLResponse)
async def index():
    return (WEB_DIR / "index.html").read_text(encoding="utf-8")


for _sub in ("css", "img", "js"):
    _dir = WEB_DIR / _sub
    if _dir.exists():
        app.mount(f"/{_sub}", StaticFiles(directory=str(_dir)), name=_sub)
