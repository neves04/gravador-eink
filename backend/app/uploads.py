"""Notes from files: audio or video uploaded on the dashboard instead of recorded on the
device. Only the sound is kept, converted to the recorder's format, and the note then
goes through the same queue (Whisper, then Ollama) as a recording.

The page sends each file as the raw body of a POST (with progress), so a large video is
streamed to disk instead of being held in memory or in a multipart temporary file."""
import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
import uuid

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.concurrency import run_in_threadpool

from . import layout, media, wav
from .db import DB, now
from .webauth import Auth

log = logging.getLogger("uploads")
_UNSAFE = re.compile(r"[\x00-\x1f\x7f/\\]")


def clean_name(name: str) -> str:
    name = _UNSAFE.sub("", (name or "").rsplit("/", 1)[-1].rsplit("\\", 1)[-1]).strip()
    return name[:200] or "file"


def make_upload_router(db: DB, s, rt, worker) -> APIRouter:
    r = APIRouter()
    auth = Auth(rt)
    incoming = s.data_dir / "incoming"
    convert_lock = threading.Lock()  # one ffmpeg at a time: the server has other work

    @r.get("/upload", response_class=HTMLResponse)
    def upload_page(request: Request):
        if (resp := auth.guard_page(request)) is not None:
            return resp
        _ = auth.tr(request)
        mb = s.max_media_bytes // (1024 * 1024)
        texts = {"sending": _("Uploading {pct}%…"), "converting": _("Converting the sound…"),
                 "done": _("Added"), "dup": _("Already uploaded"), "open": _("open the note"),
                 "failed": _("Failed"), "network": _("Connection lost: try again."),
                 "big": _("Too large")}
        body = [f"<h1>{_('Upload a file')}</h1>",
                f"<p>{_('Add a note from an audio or video file instead of the recorder: a voice message, a call or meeting recorded on the phone or computer, a video.')}</p>",
                f"<p class=mut>{_('Only the sound is kept. The note is transcribed and summarised like a recording, one at a time. Up to {mb} MB per file.', mb=mb)}</p>"]
        if not media.available():
            body.append(f"<p class=warn>{_('ffmpeg is not installed on the server, so files cannot be converted. The Docker image includes it.')}</p>")
        body.append(
            f"<fieldset><legend>{_('Files')}</legend>"
            f"<input type=file id=files multiple accept='{media.ACCEPT}'>"
            f"<p class=hint>{_('Audio: m4a, mp3, wav, ogg/opus, flac, aac, amr, wma. Video: mp4, mov, mkv, webm, avi, 3gp.')}</p>"
            f"<div class=btns><button class=primary id=go>{_('Upload')}</button></div>"
            f"<noscript><p class=warn>{_('This page needs JavaScript.')}</p></noscript>"
            "<ul id=out class=tasks></ul></fieldset>")
        body.append("<script>const T=" + json.dumps(texts) + ",MAX=" + str(s.max_media_bytes) + ";" + _JS + "</script>")
        return layout.page(db, _("Upload"), "".join(body), "upload", lang=auth.lang(request))

    @r.post("/upload")
    async def upload(request: Request, name: str = "", mtime: float | None = None):
        if (resp := auth.guard_post(request)) is not None:
            return resp
        _ = auth.tr(request)

        def fail(code: int, msg: str, **kw):
            return JSONResponse(status_code=code, content={"error": _(msg, **kw)})

        if not media.available():
            return fail(503, "ffmpeg is not installed on the server.")
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > s.max_media_bytes:
            return fail(413, "The file is larger than {mb} MB.", mb=s.max_media_bytes // (1024 * 1024))
        name = clean_name(name)
        tag = uuid.uuid4().hex
        src, out = incoming / f"upload-{tag}.part", incoming / f"upload-{tag}.wav.part"
        h, size = hashlib.sha256(), 0
        try:
            with open(src, "wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > s.max_media_bytes:
                        return fail(413, "The file is larger than {mb} MB.", mb=s.max_media_bytes // (1024 * 1024))
                    h.update(chunk)
                    f.write(chunk)
            if size == 0:
                return fail(400, "The file is empty.")
            source_sha = h.hexdigest()
            if (old := db.by_source(source_sha)):
                return {"id": old["id"], "url": f"/notes/{old['id']}", "duplicate": True}

            def convert():
                with convert_lock:
                    info = media.probe(src)
                    media.to_wav(src, out, s.media_timeout_s)
                    src.unlink(missing_ok=True)  # the original is not kept
                    dur = wav.duration_s(out)
                    hw = hashlib.sha256()
                    with open(out, "rb") as f:
                        while block := f.read(1 << 20):
                            hw.update(block)
                    with open(out, "rb+") as f:
                        os.fsync(f.fileno())
                    return info, dur, hw.hexdigest(), out.stat().st_size

            try:
                info, dur, digest, wav_bytes = await run_in_threadpool(convert)
            except media.MediaError as e:
                return fail(422, e.msg)
            t = now()
            rec_id = f"up-{time.strftime('%Y%m%d-%H%M%S', time.gmtime(t))}-{secrets.token_hex(2)}"
            recorded = media.plausible_date(info["created"], t) or media.plausible_date(
                mtime / 1000 if mtime else None, t)
            os.replace(out, s.audio_dir / f"{rec_id}.wav")
            db.insert({"id": rec_id, "device_id": "upload", "sha256": digest, "bytes": wav_bytes,
                       "duration_s": dur, "recorded_at": recorded, "received_at": t,
                       "status": "queued", "source_name": name, "source_sha256": source_sha})
        finally:
            src.unlink(missing_ok=True)
            out.unlink(missing_ok=True)
        worker.notify()
        log.info("uploaded file %s as %s: %d bytes, %.1f s of sound", name, rec_id, size, dur or 0)
        return {"id": rec_id, "url": f"/notes/{rec_id}", "duplicate": False}

    return r


# One file at a time, in order, with progress. Texts come from T (translated).
_JS = r"""
const $=s=>document.querySelector(s);
function line(f){const li=document.createElement('li');li.innerHTML='<span></span><small class=mut></small>';
 li.firstChild.textContent=f.name;$('#out').appendChild(li);return li.lastChild;}
function send(f,st){return new Promise(ok=>{
 if(f.size>MAX){st.textContent=T.big;st.className='warn';return ok();}
 const x=new XMLHttpRequest();
 x.open('POST','/upload?name='+encodeURIComponent(f.name)+'&mtime='+(f.lastModified||''));
 x.setRequestHeader('Content-Type','application/octet-stream');
 x.upload.onprogress=e=>{if(e.lengthComputable){const p=Math.floor(100*e.loaded/e.total);
  st.textContent=p<100?T.sending.replace('{pct}',p):T.converting;}};
 x.onload=()=>{let d={};try{d=JSON.parse(x.responseText)}catch(e){}
  if(x.status==200&&d.url){st.innerHTML='';st.append((d.duplicate?T.dup:T.done)+' · ');
   const a=document.createElement('a');a.href=d.url;a.textContent=T.open;st.append(a);st.className='ok';}
  else{st.textContent=T.failed+': '+(d.error||x.status);st.className='warn';}ok();};
 x.onerror=()=>{st.textContent=T.network;st.className='warn';ok();};
 x.send(f);});}
$('#go').onclick=async()=>{const fs=[...$('#files').files];if(!fs.length)return;
 $('#go').disabled=true;for(const f of fs)await send(f,line(f));$('#go').disabled=false;$('#files').value='';};
"""
