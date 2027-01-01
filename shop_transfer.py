import os
import re
from datetime import datetime, timezone
from typing import List, Optional

from bson import ObjectId
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, Response
from pymongo import MongoClient

app = FastAPI()

MONGO_URI = os.getenv("MONGO_URI", "").strip()
MONGO_DB = os.getenv("MONGO_DB", "g3_smartnet").strip()
SYNC_TOKEN = os.getenv("G3_SYNC_TOKEN", "").strip()

if not MONGO_URI:
    raise RuntimeError("MONGO_URI environment variable is required")

mongo_client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)
jobs_col = mongo_client[MONGO_DB]["print_jobs"]

HTML_PAGE = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>g3smartesevai_Print - Quick File Transfer</title>
  <style>
    body { font-family: system-ui, sans-serif; background: #f4f6f9; margin: 0; padding: 20px; display: flex; justify-content: center; }
    .card { background: #fff; max-width: 420px; width: 100%; padding: 24px; border-radius: 14px; box-shadow: 0 4px 16px rgba(0,0,0,0.08); }
    h2 { margin: 0 0 6px; color: #1a202c; font-size: 22px; }
    p.sub { margin: 0 0 20px; color: #4a5568; font-size: 14px; }
    label { display: block; font-weight: 600; margin-bottom: 6px; color: #2d3748; font-size: 14px; }
    input[type="text"], input[type="file"] { width: 100%; box-sizing: border-box; padding: 12px; margin-bottom: 16px; border: 1px solid #cbd5e0; border-radius: 8px; font-size: 15px; }
    button { width: 100%; background: #2563eb; color: #fff; border: none; padding: 14px; border-radius: 8px; font-size: 16px; font-weight: 600; cursor: pointer; }
    button:disabled { background: #93c5fd; }
    .status { margin-top: 16px; padding: 12px; border-radius: 8px; display: none; font-size: 14px; text-align: center; }
    .success { background: #dcfce7; color: #166534; display: block; }
    .error { background: #fee2e2; color: #991b1b; display: block; }
  </style>
</head>
<body>
  <div class="card">
    <h2>g3smartesevai_Print</h2>
    <p class="sub">No 55 Near Mutumariamman kovil lakshmipuram chrompet • Send files directly to shop PC</p>
    <form id="uploadForm">
      <label for="customerName">Your Name (உங்கள் பெயர்)</label>
      <input type="text" id="customerName" name="customer_name" placeholder="Enter your name" required />

      <label for="files">Select PDF / Photos (ஃபைல்களைத் தேர்ந்தெடுக்கவும்)</label>
      <input type="file" id="files" name="files" multiple required />

      <button type="submit" id="submitBtn">Send Files to PC</button>
    </form>
    <div id="statusBox" class="status"></div>
  </div>

  <script>
    const form = document.getElementById('uploadForm');
    const btn = document.getElementById('submitBtn');
    const statusBox = document.getElementById('statusBox');

    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      btn.disabled = true;
      btn.textContent = 'Sending... Please wait';
      statusBox.className = 'status';

      const formData = new FormData(form);
      try {
        const res = await fetch('/upload', { method: 'POST', body: formData });
        const data = await res.json();
        if (res.ok) {
          statusBox.textContent = `✅ ${data.count} file(s) sent successfully! Please tell your name at the counter.`;
          statusBox.classList.add('success');
          form.reset();
        } else {
          throw new Error(data.detail || 'Upload failed');
        }
      } catch (err) {
        statusBox.textContent = '❌ Error sending file. Please try again.';
        statusBox.classList.add('error');
      } finally {
        btn.disabled = false;
        btn.textContent = 'Send Files to PC';
      }
    });
  </script>
</body>
</html>
"""


def verify_token(x_sync_token: Optional[str]) -> None:
    if SYNC_TOKEN and x_sync_token != SYNC_TOKEN:
        raise HTTPException(status_code=401, detail="Unauthorized")


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
async def home():
    return HTML_PAGE


@app.post("/upload")
async def upload_files(
    customer_name: str = Form(...), files: List[UploadFile] = File(...)
):
    cleaned_customer = customer_name.strip() or "Customer"
    safe_name = re.sub(r"[^a-zA-Z0-9_-]", "_", cleaned_customer) or "Customer"
    timestamp = datetime.now(timezone.utc).strftime("%H%M%S")
    saved_files = []

    for file in files:
        raw_name = os.path.basename(file.filename or "upload")
        clean_filename = re.sub(r"[^a-zA-Z0-9._-]", "_", raw_name) or "upload"
        final_name = f"{safe_name}_{timestamp}_{clean_filename}"

        content = await file.read()
        if len(content) > 12 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="File too large (max 12MB)")

        jobs_col.insert_one(
            {
                "customer_name": cleaned_customer,
                "original_filename": raw_name,
                "saved_filename": final_name,
                "data": content,
                "size_bytes": len(content),
                "status": "pending",
                "uploaded_at": datetime.now(timezone.utc),
            }
        )
        saved_files.append(final_name)

    return {"status": "ok", "count": len(saved_files), "files": saved_files}


@app.get("/jobs")
async def list_pending_jobs(x_sync_token: Optional[str] = Header(default=None)):
    verify_token(x_sync_token)
    docs = list(jobs_col.find({"status": "pending"}, {"data": 0}).sort("uploaded_at", 1))
    return [
        {
            "id": str(d["_id"]),
            "customer_name": d.get("customer_name"),
            "saved_filename": d.get("saved_filename"),
            "size_bytes": d.get("size_bytes", 0),
        }
        for d in docs
    ]


@app.get("/download/{job_id}")
async def download_job(job_id: str, x_sync_token: Optional[str] = Header(default=None)):
    verify_token(x_sync_token)
    try:
        oid = ObjectId(job_id)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid job ID")

    doc = jobs_col.find_one({"_id": oid})
    if not doc or "data" not in doc:
        raise HTTPException(status_code=404, detail="Job not found")

    headers = {"Content-Disposition": f'attachment; filename="{doc["saved_filename"]}"'}
    return Response(content=doc["data"], media_type="application/octet-stream", headers=headers)


@app.post("/done/{job_id}")
async def mark_done(job_id: str, x_sync_token: Optional[str] = Header(default=None)):
    verify_token(x_sync_token)
    try:
        oid = ObjectId(job_id)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid job ID")

    res = jobs_col.update_one(
        {"_id": oid},
        {"$unset": {"data": ""}, "$set": {"status": "synced", "synced_at": datetime.now(timezone.utc)}},
    )
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"status": "ok"}
