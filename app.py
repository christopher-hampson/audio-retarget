import logging
import math
import os
import shutil
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Lock
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException
from engine import remix, MAX_TARGET_SECONDS

log = logging.getLogger('uvicorn.error')
ROOT = Path(os.environ.get('WORK_DIR', '/tmp/audio-retarget')).resolve()
INDEX = Path(__file__).resolve().parent / 'static' / 'index.html'
MAX_UPLOAD = 150 * 1024 * 1024
MAX_BODY = MAX_UPLOAD + 1024 * 1024  # Allow multipart headers and form fields.
TTL = 3600
jobs = {}
lock = Lock()


@asynccontextmanager
async def lifespan(app: FastAPI):
    ROOT.mkdir(parents=True, exist_ok=True)
    # Job state is in memory; this directory must belong to a single worker.
    with lock:
        jobs.clear()
        for old in ROOT.iterdir():
            if old.is_dir() and len(old.name) == 32 and all(c in '0123456789abcdef' for c in old.name):
                shutil.rmtree(old, ignore_errors=True)
    app.state.pool = ThreadPoolExecutor(max_workers=1)
    try:
        yield
    finally:
        app.state.pool.shutdown(wait=True)


class UploadLimitMiddleware:
    """Limit the entire request even when Content-Length is absent."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['method'] != 'POST' or scope['path'] != '/api/jobs':
            return await self.app(scope, receive, send)
        headers = dict(scope.get('headers', []))
        length = headers.get(b'content-length')
        if length is not None:
            try:
                if int(length) > MAX_BODY:
                    return await JSONResponse({'error': 'Upload exceeds the 150 MB limit.'}, 413)(scope, receive, send)
            except ValueError:
                return await JSONResponse({'error': 'Invalid Content-Length.'}, 400)(scope, receive, send)
        received = 0

        async def bounded_receive():
            nonlocal received
            message = await receive()
            if message['type'] == 'http.request':
                received += len(message.get('body', b''))
                if received > MAX_BODY:
                    raise HTTPException(413, 'Upload exceeds the 150 MB limit.')
            return message

        return await self.app(scope, bounded_receive, send)


app = FastAPI(title='Audio Retarget', version='2.0.0', lifespan=lifespan)
app.add_middleware(UploadLimitMiddleware)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    return JSONResponse({'error': exc.detail}, status_code=exc.status_code, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    return JSONResponse({'error': 'Invalid or missing form fields.', 'details': [
        {'field': '.'.join(map(str, e['loc'])), 'message': e['msg']} for e in exc.errors()
    ]}, status_code=422)


def cleanup():
    # Called only while holding the lock. Active jobs are never removed.
    now = time.time()
    for key, job in list(jobs.items()):
        if job['state'] in ('done', 'error') and now - job['updated'] > TTL:
            shutil.rmtree(ROOT / key, ignore_errors=True)
            del jobs[key]


def update(key, **kwargs):
    with lock:
        jobs[key].update(kwargs, updated=time.time())


def clear_intermediates(folder, keep=None):
    for path in folder.iterdir():
        if path != keep:
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)


def work(key, source, target, ending, fmt, fade, brute):
    folder = ROOT / key
    try:
        update(key, state='running', stage='Preparing audio')
        output, original, actual = remix(source, folder, target, ending, fmt, fade, brute,
                                         lambda msg: update(key, stage=msg))
        clear_intermediates(folder, output)
        update(key, state='done', stage='Remix ready', original=original, actual=actual, output=output.name)
    except Exception as exc:
        log.exception('Remix failed')
        try:
            clear_intermediates(folder)
        finally:
            update(key, state='error', stage='Processing failed', error=str(exc)[-1500:])


@app.get('/', response_class=FileResponse, include_in_schema=False)
def index():
    return FileResponse(INDEX, media_type='text/html')


@app.get('/health')
def health():
    return {'ok': True}


@app.post('/api/jobs', status_code=202)
def create_job(request: Request, audio: UploadFile = File(...), duration: str = Form(...),
               fade: str = Form('5'), ending: str = Form('exact'),
               fmt: str = Form('wav', alias='format'), brute: bool = Form(False)):
    if not audio.filename:
        raise HTTPException(400, 'Select an audio file.')
    if audio.size is not None and audio.size > MAX_UPLOAD:
        raise HTTPException(413, 'Upload exceeds the 150 MB limit.')
    try:
        target = float(duration)
        fade_seconds = float(fade)
        if not math.isfinite(target) or not 2 <= target <= MAX_TARGET_SECONDS:
            raise ValueError('Target must be between 2 seconds and 30 minutes.')
        if not math.isfinite(fade_seconds) or not 0 <= fade_seconds <= 20:
            raise ValueError('Fade must be between 0 and 20 seconds.')
        if ending not in ('exact', 'outro') or fmt not in ('wav', 'flac', 'mp3'):
            raise ValueError('Invalid output options.')
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    key = uuid.uuid4().hex
    folder = ROOT / key
    filename = Path(audio.filename.replace('\\', '/')).name or 'audio'
    with lock:
        cleanup()
        if sum(j['state'] in ('queued', 'running') for j in jobs.values()) >= 3 or len(jobs) >= 20:
            raise HTTPException(429, 'Service is busy. Delete completed jobs or try again later.')
        jobs[key] = dict(state='queued', stage='Queued', target=target, ending=ending,
                         updated=time.time(), filename=filename)
    try:
        folder.mkdir()
        source = folder / 'upload.bin'
        total = 0
        with source.open('wb') as f:
            while chunk := audio.file.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_UPLOAD:
                    raise HTTPException(413, 'Upload exceeds the 150 MB limit.')
                f.write(chunk)
        if total == 0:
            raise HTTPException(400, 'The uploaded file is empty.')
        request.app.state.pool.submit(work, key, source, target, ending, fmt, fade_seconds, brute)
    except Exception as exc:
        with lock:
            jobs.pop(key, None)
        shutil.rmtree(folder, ignore_errors=True)
        if isinstance(exc, HTTPException):
            raise
        log.exception('Upload failed')
        raise HTTPException(500, 'Could not save upload.') from exc
    return {'id': key}


@app.get('/api/jobs/{key}')
def status(key: str):
    with lock:
        cleanup()
        job = jobs.get(key)
        if job is None:
            raise HTTPException(404, 'Job not found.')
        return {k: v for k, v in job.items() if k not in ('output', 'updated')}


@app.get('/api/jobs/{key}/audio', response_class=FileResponse)
def result(key: str, download: bool = Query(False)):
    with lock:
        cleanup()
        job = jobs.get(key)
        if not job or job['state'] != 'done':
            raise HTTPException(404, 'Result not found.')
        path = ROOT / key / job['output']
        name = Path(job['filename']).stem + '-retargeted' + path.suffix
        job['updated'] = time.time()
        media_type = {'.wav': 'audio/wav', '.flac': 'audio/flac', '.mp3': 'audio/mpeg'}[path.suffix]
        return FileResponse(path, filename=name, media_type=media_type,
                            content_disposition_type='attachment' if download else 'inline')


@app.delete('/api/jobs/{key}', status_code=204, response_class=Response)
def delete(key: str):
    with lock:
        job = jobs.get(key)
        if not job:
            raise HTTPException(404, 'Job not found.')
        if job['state'] not in ('done', 'error'):
            raise HTTPException(409, 'Job is still running.')
        shutil.rmtree(ROOT / key, ignore_errors=True)
        del jobs[key]
    return Response(status_code=204)
