import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import app as service


class APITest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = patch.object(service, 'ROOT', Path(self.tmp.name))
        root.start()
        self.addCleanup(root.stop)
        self.client = TestClient(service.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def test_gui_and_schema(self):
        self.assertIn('Audio Retarget', self.client.get('/').text)
        self.assertEqual(self.client.get('/health').json(), {'ok': True})
        self.assertEqual(self.client.get('/docs').status_code, 200)
        self.assertIn('/api/jobs', self.client.get('/openapi.json').json()['paths'])

    def test_job_lifecycle(self):
        def fake_remix(source, folder, target, ending, fmt, fade, brute, update):
            self.assertEqual(source.read_bytes(), b'test audio')
            self.assertTrue(brute)
            self.assertEqual(fmt, 'mp3')
            output = folder / 'remix.mp3'
            output.write_bytes(b'0123456789')
            return output, 3.0, target

        with patch.object(service, 'remix', side_effect=fake_remix):
            r = self.client.post('/api/jobs', files={'audio': ('example.wav', b'test audio')},
                                 data={'duration': '6.25', 'format': 'mp3', 'brute': 'true'})
            self.assertEqual(r.status_code, 202, r.text)
            url = '/api/jobs/' + r.json()['id']
            for _ in range(100):
                job = self.client.get(url).json()
                if job['state'] in ('done', 'error'):
                    break
                time.sleep(0.02)
            self.assertEqual(job['state'], 'done', job)
            self.assertEqual(job['actual'], 6.25)
            audio = self.client.get(url + '/audio')
            self.assertEqual(audio.content, b'0123456789')
            self.assertIn('inline', audio.headers['content-disposition'])
            ranged = self.client.get(url + '/audio', headers={'Range': 'bytes=2-4'})
            self.assertEqual(ranged.status_code, 206)
            self.assertEqual(ranged.content, b'234')
            download = self.client.get(url + '/audio?download=1')
            self.assertIn('attachment', download.headers['content-disposition'])
            self.assertEqual(self.client.delete(url).status_code, 204)
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_validation_and_size_limit(self):
        files = {'audio': ('a.wav', b'audio')}
        self.assertEqual(self.client.post('/api/jobs', files=files, data={'duration': 'NaN'}).status_code, 400)
        self.assertEqual(self.client.post('/api/jobs', files=files, data={'duration': '6', 'format': 'bad'}).status_code, 400)
        self.assertEqual(self.client.post('/api/jobs', files=files).status_code, 422)
        self.assertEqual(self.client.post('/api/jobs', files={'audio': ('a.wav', b'')}, data={'duration': '6'}).status_code, 400)
        with patch.object(service, 'MAX_UPLOAD', 4):
            self.assertEqual(self.client.post('/api/jobs', files=files, data={'duration': '6'}).status_code, 413)
        with patch.object(service, 'MAX_BODY', 4):
            self.assertEqual(self.client.post('/api/jobs', files=files, data={'duration': '6'}).status_code, 413)
            # Explicit streaming body without a Content-Length.
            headers = {'Content-Type': 'multipart/form-data; boundary=xyz'}
            response = self.client.post('/api/jobs', headers=headers, content=iter([b'--xyz\r\n', b'hello']))
            self.assertEqual(response.status_code, 413, response.text)


if __name__ == '__main__':
    unittest.main()
