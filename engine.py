"""Audio retargeting worker; PyMusicLooper discovers musical loop points."""
import json
import math
import subprocess
from pathlib import Path

MAX_SOURCE_SECONDS = 600
MAX_TARGET_SECONDS = 1800


def run(args, timeout=900):
    result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout or 'Audio tool failed.')[-2000:])
    return result.stdout


def duration(path):
    result = json.loads(run(['ffprobe', '-v', 'error', '-protocol_whitelist', 'file,pipe', '-select_streams', 'a:0',
                             '-show_entries', 'stream=duration:format=duration',
                             '-of', 'json', str(path)], 30))
    if not result.get('streams'):
        raise ValueError('No audio stream found.')
    for value in (result['streams'][0].get('duration'), result.get('format', {}).get('duration')):
        try:
            seconds = float(value)
            if math.isfinite(seconds) and seconds > 0:
                return seconds
        except (ValueError, TypeError):
            pass
    raise ValueError('Cannot determine audio duration.')


def remix(source, work, target, ending, fmt, fade, brute, update):
    work = Path(work)
    update('Decoding audio')
    original = duration(source)
    if original > MAX_SOURCE_SECONDS:
        raise ValueError('Source audio must be no more than 10 minutes.')
    if original < 2:
        raise ValueError('Source audio must be at least 2 seconds.')
    if target <= original:
        raise ValueError(f'Target must exceed the original duration ({original:.2f} s).')
    # Bound decoded size and keep the processing stereo, at a standard sample rate.
    decoded = work / 'source.wav'
    run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-protocol_whitelist', 'file,pipe', '-i', str(source), '-map', '0:a:0',
         '-vn', '-ac', '2', '-ar', '44100', '-t', '601', '-c:a', 'pcm_s16le', str(decoded)], 120)
    actual_source = duration(decoded)
    if actual_source > MAX_SOURCE_SECONDS or target <= actual_source:
        raise ValueError('Decoded source exceeds the limit or target is not longer than the source.')
    generated = work / 'generated'
    generated.mkdir()
    update('Finding musical loop points and rendering')
    cmd = ['pymusiclooper', 'extend', '--path', str(decoded), '--extended-length', str(target),
           '--format', 'WAV', '--output-dir', str(generated)]
    if ending == 'outro':
        cmd.append('--disable-fade-out')
    else:
        cmd += ['--fade-length', '0']
    if brute:
        cmd.append('--brute-force')
    run(cmd)
    outputs = list(generated.rglob('*.wav'))
    if len(outputs) != 1:
        raise RuntimeError('No unique remix was created. Try another recording or enable thorough search.')
    intermediate = outputs[0]
    rendered = duration(intermediate)
    update('Encoding the result')
    output = work / f'remix.{fmt}'
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(intermediate), '-map', '0:a:0']
    if ending == 'exact':
        # Do not stretch or pad. Reject unexpected duration discrepancies instead.
        if rendered < target - 0.05 or rendered > target + 0.05:
            raise RuntimeError(f'Engine produced {rendered:.3f}s, not the requested {target:.3f}s.')
        cmd += ['-t', str(target)]
        fade = min(fade, target / 4)
        if fade > 0:
            cmd += ['-af', f'afade=t=out:st={target-fade:.6f}:d={fade:.6f}']
    codec = {'wav': ['-c:a', 'pcm_s16le'], 'flac': ['-c:a', 'flac'],
             'mp3': ['-c:a', 'libmp3lame', '-b:a', '320k']}[fmt]
    run(cmd + codec + [str(output)], 180)
    result = duration(output)
    if ending == 'exact' and abs(result - target) > 0.08:
        raise RuntimeError('Encoded duration differs unexpectedly from target.')
    return output, original, result
