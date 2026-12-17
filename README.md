# Audio Retarget

Self-hosted browser GUI for extending music using PyMusicLooper 3.8.0 and FFmpeg. No GPU or external API required. This is musical loop extension, not a multi-splice structural arranger such as Radiotool; it identifies a suitable internal segment and repeats it. Best for instrumental music or tracks with recurring sections. Vocals and nonrepetitive audio may sound awkward or produce no suitable loop.

## Install

Extract the project on your Docker host (e.g. `/opt/containers/audio-retarget`) and run:

```bash
cd /opt/containers/audio-retarget
sudo docker compose up -d --build
sudo docker compose logs -f audio-retarget
```

Open `http://SERVER-IP:7865`. Change the external port by setting `PORT=7866` in a `.env` file. For a reverse proxy on the same machine, set `BIND_ADDRESS=127.0.0.1`; for a proxy on a separate VM, keep the LAN interface accessible (optionally set `BIND_ADDRESS` to that LAN IP). Example Caddy configuration (replace hostname and address):

```caddy
music.example.com {
    reverse_proxy 192.168.1.x:7865
}
```

**Do not expose directly to the internet.** There is no built-in login. Use LAN access, a VPN, or put authentication (e.g. Authelia) in front of it. All uploaded files are treated as untrusted media; the process runs as non-root with restricted Docker capabilities. Still, this is intended for trusted users, not a public multi-tenant service. Keep dependencies patched.

## Use

1. Select an audio file, optionally preview it in the browser.
2. Enter a target in seconds or MM:SS, longer than the original.
3. Choose exact duration (fade-out) or keep the original ending (may exceed target by up to one detected loop).
4. Choose WAV, FLAC or MP3 and generate. Preview and download the result.

The exact-duration mode does not use time stretching; WAV/FLAC should match the requested length to sample/rounding precision. MP3 encoder padding may produce a small difference. Audio is decoded to stereo PCM, 44.1 kHz, 16-bit; original metadata is not preserved. Fade is applied to the final render, capped at 25% of target length. In original-ending mode the target is a lower bound and the original outro is retained.

## Limits and storage

- 150 MB upload limit; source 2 seconds–10 minutes; target up to 30 minutes.
- One render at a time, up to three pending/active jobs; twenty total jobs. CPU limit 2 cores, memory limit 3 GB. Thorough search can take a long time and may exceed these resource limits for some recordings.
- No volume needed; temporary files live inside the container. Source/intermediate audio is deleted after processing. Completed results expire after an hour of inactivity (cleanup on API requests); delete manually from the GUI or recreate the container to remove them immediately. Job state is not persistent; restarting a worker loses the job state. Do not use multiple Uvicorn workers.
- On failure, try a shorter source or standard search. Nonrepetitive clips may not have a suitable loop.

## Maintenance

```bash
sudo docker compose ps
sudo docker compose logs --tail=100 audio-retarget
sudo docker compose down
```

## Validation

`python -m unittest discover -s tests` tests the duration and encoding path using a simulated PyMusicLooper process, with real FFmpeg. The actual third-party loop analysis and container build must be verified on the host. The service uses the documented PyMusicLooper CLI; see https://github.com/arkrow/PyMusicLooper .

## Web application

FastAPI serves the plain HTML/CSS/JavaScript interface from `static/index.html` at `/`.
There is no template engine, frontend build step, Flask or Gunicorn. Uvicorn serves
HTTP and a single executor handles audio processing without blocking API polling.
Interactive API documentation is at `/docs` and the OpenAPI specification at `/openapi.json`.

For local development on Ubuntu, install `uv` (https://docs.astral.sh/uv/getting-started/installation/) and the system audio libraries. The project pins Python 3.12; uv can install it automatically.

```bash
sudo apt update
sudo apt install ffmpeg libsndfile1 libportaudio2
uv sync
uv run uvicorn app:app --host 127.0.0.1 --port 7865
```

Open http://localhost:7865. `uv sync` creates `.venv` and generates `uv.lock` if it is not present. Keep that lockfile for reproducible local installs (`uv sync --locked`).

Run the API and engine tests with
`uv run python -m unittest discover -s tests -v`. The default development dependency group includes httpx.
The API test uses a simulated remix worker; it does not verify real loop analysis.
