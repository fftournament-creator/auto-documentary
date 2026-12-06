"""MCP server: Claude chat se documentary banao.
Tools: start_video(topic, lang, scenes) -> job_id, check_video(job_id) -> status/link.
Video asal me main.py chalata hai (Gemini + Pixabay + edge-tts + MoviePy).
"""
import os, sys, uuid, glob, subprocess, threading
from mcp.server.fastmcp import FastMCP
from starlette.responses import FileResponse, PlainTextResponse

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.getenv("PORT", "8000"))
BASE = (os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL")
        or f"http://localhost:{PORT}").rstrip("/")
SECRET = os.getenv("MCP_SECRET", "change-me")
JOBS_DIR = os.path.join(HERE, "jobs")
os.makedirs(JOBS_DIR, exist_ok=True)

mcp = FastMCP("auto-documentary", host="0.0.0.0", port=PORT,
              streamable_http_path=f"/{SECRET}/mcp")
jobs = {}  # job_id -> {"status", "topic", "file", "error"}


def run_job(jid, topic, lang, scenes):
    d = os.path.join(JOBS_DIR, jid)
    os.makedirs(d, exist_ok=True)
    try:
        p = subprocess.run(
            [sys.executable, os.path.join(HERE, "main.py"), topic,
             "--lang", lang, "--scenes", str(scenes)],
            cwd=d, capture_output=True, text=True, timeout=3000)
        vids = glob.glob(os.path.join(d, "out", "*.mp4"))
        if p.returncode == 0 and vids:
            jobs[jid].update(status="done", file=vids[0])
        else:
            msg = (p.stderr or p.stdout or "")[-500:] or f"exit code {p.returncode} (shayad memory khatam)"
            jobs[jid].update(status="failed", error=msg)
    except Exception as e:
        jobs[jid].update(status="failed", error=str(e))


@mcp.tool()
def start_video(topic: str, lang: str = "en", scenes: int = 3) -> str:
    """Documentary video banana shuru karo. lang: en, hi ya ur. scenes: 2 se 8.
    Video banne me 5-15 minute lagte hain. Job id milega, phir check_video use karo."""
    if lang not in ("en", "hi", "ur"):
        return "lang sirf en, hi ya ur ho sakti hai."
    scenes = max(2, min(int(scenes), 8))
    if any(j["status"] == "running" for j in jobs.values()):
        return "Pehle wali video abhi ban rahi hai. Usko khatam hone do."
    jid = uuid.uuid4().hex[:10]
    jobs[jid] = {"status": "running", "topic": topic, "file": None, "error": None}
    threading.Thread(target=run_job, args=(jid, topic, lang, scenes), daemon=True).start()
    return f"Shuru ho gayi. job_id = {jid}. 5-15 minute baad check_video(job_id) chalao."


@mcp.tool()
def check_video(job_id: str) -> str:
    """Video ka status batata hai, aur ban jaye to download link deta hai."""
    j = jobs.get(job_id)
    if not j:
        return "Ye job_id nahi mila (server restart hua ho to jobs reset ho jate hain)."
    if j["status"] == "running":
        return f"Abhi ban rahi hai: {j['topic']}. Thodi der baad dobara check karo."
    if j["status"] == "failed":
        return f"Fail ho gayi. Error: {j['error']}"
    return f"Video tayyar hai: {BASE}/video/{job_id}"


@mcp.custom_route("/video/{jid}", methods=["GET"])
async def video(request):
    j = jobs.get(request.path_params["jid"])
    if not j or j["status"] != "done":
        return PlainTextResponse("Not found", status_code=404)
    return FileResponse(j["file"], media_type="video/mp4", filename="documentary.mp4")


@mcp.custom_route("/", methods=["GET"])
async def health(request):
    return PlainTextResponse("ok")


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
