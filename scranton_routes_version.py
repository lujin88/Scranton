"""Version check and Scranton self-update routes.

Split out of app.py (12-04). The server's state lives in app and is set at startup, so it is read
from there at call time (A = app): tests that patch app.<name> still reach this code."""
from fastapi import APIRouter
from fastapi.responses import FileResponse
from fastapi.responses import JSONResponse
from pathlib import Path
import asyncio
import json

router = APIRouter()


def _app():
    import app
    return app


def _read_local_version() -> str:
    """Read version from VERSION file in project root."""
    vfile = Path(__file__).parent / "VERSION"
    try:
        return vfile.read_text().strip()
    except Exception:
        return ""


def _detect_install_kind() -> str:
    """Detect how this copy was installed: official_git, fork, or unknown."""
    import subprocess
    try:
        result = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=5,
            cwd=Path(__file__).parent,
        )
        url = result.stdout.strip().lower()
        if "bcurts/agentchattr" in url:
            return "official_git"
        elif url:
            return "fork"
    except Exception:
        pass
    return "unknown"


def _fetch_latest_release() -> dict | None:
    """Fetch latest release from GitHub API, with 30-min cache."""
    A = _app()
    import time
    import urllib.request

    now = time.time()
    if A._version_cache["data"] and (now - A._version_cache["fetched_at"]) < A._VERSION_CACHE_TTL:
        return A._version_cache["data"]

    try:
        req = urllib.request.Request(
            "https://api.github.com/repos/bcurts/agentchattr/releases/latest",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "agentchattr"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
            result = {
                "tag": data.get("tag_name", ""),
                "url": data.get("html_url", ""),
            }
            A._version_cache["data"] = result
            A._version_cache["fetched_at"] = now
            return result
    except Exception:
        return A._version_cache.get("data")


def _compare_versions(current: str, latest_tag: str) -> str:
    """Compare version strings. Returns 'behind', 'current', or 'unknown'."""
    # Strip leading 'v' from tag
    latest = latest_tag.lstrip("v")
    if not current or not latest:
        return "unknown"
    try:
        from packaging.version import Version
        if Version(current) < Version(latest):
            return "behind"
        return "current"
    except Exception:
        return "unknown"


@router.get("/api/version_check")
async def version_check():
    """Check for newer releases on GitHub."""
    current = _read_local_version()
    # Scranton is a private fork: don't contact api.github.com about upstream
    # releases. Pull upstream changes deliberately instead.
    return JSONResponse({"current": current, "latest": "", "state": "unknown", "url": ""})
    loop = asyncio.get_event_loop()
    release = await loop.run_in_executor(None, _fetch_latest_release)

    if not release or not release.get("tag"):
        return JSONResponse({"current": current, "latest": "", "state": "unknown", "url": ""})

    latest_tag = release["tag"]
    install_kind = _detect_install_kind()
    comparison = _compare_versions(current, latest_tag)

    if comparison == "behind":
        if install_kind == "official_git":
            state = "update_available"
        elif install_kind == "fork":
            state = "upstream_update"
        else:
            state = "unknown"
    elif comparison == "current":
        state = "current"
    else:
        state = "unknown"

    return JSONResponse({
        "current": current,
        "latest": latest_tag,
        "state": state,
        "url": release.get("url", ""),
    })


def _thumbnail(filepath: Path, upload_dir: Path, w: int):
    """A smaller copy of an uploaded picture for the chat (Lu, 11-10: the phone fetched 179 MB of
    full-size images on every load). Made once, kept in uploads/.thumbs. None if it can't be made."""
    if filepath.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
        return None   # SVG and GIF (may be animated) are served as they are
    out = upload_dir.resolve() / ".thumbs" / f"{filepath.stem}-{w}.webp"
    if out.is_file() and out.stat().st_mtime >= filepath.stat().st_mtime:
        return out
    try:
        from PIL import Image
        with Image.open(filepath) as im:
            if im.width <= w:
                return None   # already small: the original is the thumbnail
            im = im.convert("RGBA") if im.mode in ("P", "LA", "RGBA") else im.convert("RGB")
            im.thumbnail((w, w * 4))
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(".tmp")
            im.save(tmp, "WEBP", quality=82, method=4)
            tmp.replace(out)
        return out
    except Exception:
        return None   # Pillow missing or an odd file: fall back to the original


@router.get("/uploads/{filename}")
async def serve_upload(filename: str, w: int | None = None):
    A = _app()
    upload_dir = Path(A.config.get("images", {}).get("upload_dir", "./uploads"))
    filepath = (upload_dir / filename).resolve()
    if not filepath.is_relative_to(upload_dir.resolve()):
        return JSONResponse({"error": "invalid path"}, status_code=400)
    if filepath.is_file() and w in A._THUMB_WIDTHS and filepath.suffix.lower() in A.IMAGE_UPLOAD_EXTS:
        thumb = await asyncio.to_thread(_thumbnail, filepath, upload_dir, w)
        if thumb is not None:
            return FileResponse(thumb, media_type="image/webp", headers={"X-Content-Type-Options": "nosniff", **A._UPLOAD_CACHE})
    if filepath.is_file():
        if filepath.suffix.lower() == ".svg":
            # an SVG opened in its own tab would run its scripts on Scranton's origin
            return FileResponse(filepath, media_type="image/svg+xml",
                                headers={"Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'",
                                         "X-Content-Type-Options": "nosniff"})
        if filepath.suffix.lower() in A.IMAGE_UPLOAD_EXTS:
            return FileResponse(filepath, headers={"X-Content-Type-Options": "nosniff", **A._UPLOAD_CACHE})
        # Documents are downloads, never executable same-origin pages.
        return FileResponse(filepath, media_type="application/octet-stream",
                            filename=filepath.name,
                            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})
    return JSONResponse({"error": "not found"}, status_code=404)
