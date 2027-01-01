import os
import re
from datetime import datetime
from typing import List

from bson import ObjectId
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, StreamingResponse
from gridfs import GridFSBucket
from pymongo import MongoClient

app = FastAPI()

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017/")
DB_NAME = os.getenv("MONGO_DB", "g3_smartnet")
SYNC_TOKEN = os.getenv("G3_SYNC_TOKEN", "")  # Optional shared secret for sync_from_cloud.py

mongo_client = MongoClient(MONGO_URI)
db = mongo_client[DB_NAME]
jobs_col = db["print_jobs"]
fs_bucket = GridFSBucket(db, bucket_name="print_files")

HTML_PAGE = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>G3 Smart Net - Quick File Transfer</title>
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
    <h2>E-Sevai_G3SmartNet_Print</h2>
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


def _check_token(token: str | None):
    if SYNC_TOKEN and token != SYNC_TOKEN:
        raise HTTPException(status_code=401, detail="Unauthorized")


@app.get("/", response_class=HTMLResponse)
async def home():
    return HTML_PAGE


@app.post("/upload")
async def upload_files(
    customer_name: str = Form(...), files: List[UploadFile] = File(...)
):
    cleaned_customer = customer_name.strip() or "Customer"
    safe_name = re.sub(r"[^a-zA-Z0-9_-]", "_", cleaned_customer) or "Customer"
    timestamp = datetime.utcnow().strftime("%H%M%S")
    saved_files = []

    for file in files:
        clean_filename = os.path.basename(file.filename or "upload")
        final_name = f"{safe_name}_{timestamp}_{clean_filename}"
        content = await file.read()

        grid_id = fs_bucket.upload_from_stream(
            final_name,
            content,
            metadata={"customer_name": cleaned_customer, "original_filename": clean_filename},
        )

        jobs_col.insert_one(
            {
                "customer_name": cleaned_customer,
                "original_filename": clean_filename,
                "saved_filename": final_name,
                "gridfs_id": grid_id,
                "size_bytes": len(content),
                "status": "pending",
                "uploaded_at": datetime.utcnow(),
            }
        )
        saved_files.append(final_name)

    return {"status": "ok", "count": len(saved_files), "files": saved_files}


@app.get("/files")
async def list_pending_files(token: str | None = None):
    _check_token(token)
    docs = list(jobs_col.find({"status": "pending"}).sort("uploaded_at", 1))
    return [
        {
            "job_id": str(d["_id"]),
            "saved_filename": d["saved_filename"],
            "customer_name": d.get("customer_name", "Customer"),
            "size_bytes": d.get("size_bytes", 0),
        }
        for d in docs
    ]


@app.get("/download/{job_id}")
async def download_file(job_id: str, token: str | None = None):
    _check_token(token)
    try:
        doc = jobs_col.find_one({"_id": ObjectId(job_id)})
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid job_id")
    if not doc:
        raise HTTPException(status_code=404, detail="Job not found")

    stream = fs_bucket.open_download_stream(doc["gridfs_id"])
    headers = {"Content-Disposition": f'attachment; filename="{doc["saved_filename"]}"'}
    return StreamingResponse(stream, media_type="application/octet-stream", headers=headers)


@app.post("/ack/{job_id}")
async def acknowledge_file(job_id: str, token: str | None = None):
    _check_token(token)
    try:
        res = jobs_col.update_one(
            {"_id": ObjectId(job_id)},
            {"$set": {"status": "synced", "synced_at": datetime.utcnow()}},
        )
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid job_id")
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"status": "synced", "job_id": job_id}