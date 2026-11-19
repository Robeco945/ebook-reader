"""Regression tests for correcting accidental reading progress."""
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch


class ProgressTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        os.environ['EBOOK_DATA_DIR'] = cls.temp.name
        spec = importlib.util.spec_from_file_location('reader_app', Path(__file__).resolve().parents[1] / 'app.py')
        cls.reader = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cls.reader
        # Catalog fetching is unrelated to reading progress; keep tests offline.
        with patch('threading.Thread.start'):
            spec.loader.exec_module(cls.reader)
        cls.reader.schedule_sync_export = lambda: None
        cls.reader.ensure_book_page_total_async = lambda book_id: None
        cls.client = cls.reader.app.test_client()

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        with sqlite3.connect(self.reader.DB_PATH) as db:
            db.execute('DELETE FROM library')
        for path in self.reader.SYNC_DIR.glob('*.json'):
            path.unlink()

    def put(self, **fields):
        response = self.client.put('/api/library/123', json={'title': 'Test book', 'page_total': 100, **fields})
        self.assertEqual(response.status_code, 200, response.data)
        return response.json['book']

    def correction(self, revision=1000):
        self.put(status='finished', percent=100, page=100, bookmark_word=29000)
        book = self.put(status='reading', percent=30, page=30,
                        bookmark_word=None, bookmark_text=None, progress_revision=revision)
        self.assertEqual((book['status'], book['page'], book['percent']), ('reading', 30, 30))
        self.assertIsNone(book['finished_at'])
        self.assertIsNone(book['bookmark_word'])
        return book

    def test_correct_finished_and_reopen(self):
        self.correction()
        response = self.client.get('/read/123')
        self.assertIn(b'"progress_revision": 1000', response.data)
        self.assertIn(b'id="save-progress-btn"', response.data)
        self.assertIn(b'"page": 30', response.data)

    def test_end_does_not_auto_finish(self):
        book = self.put(percent=100, page=100)
        self.assertEqual(book['status'], 'reading')
        self.assertIsNone(book['finished_at'])

    def test_furthest_progress_still_protected(self):
        self.put(status='reading', percent=60, page=60)
        book = self.put(status='reading', percent=20, page=20)
        self.assertEqual(book['page'], 60)
        book = self.put(status='reading', percent=20, page=20, progress_revision=1000)
        self.assertEqual(book['page'], 20)

    def test_stale_finished_request_cannot_undo_correction(self):
        self.correction()
        for revision in (None, 0, 999):
            fields = {} if revision is None else {'progress_revision': revision}
            book = self.put(status='finished', percent=100, page=100, bookmark_word=29000, **fields)
            self.assertIsNone(book['bookmark_word'])
            self.assertEqual((book['status'], book['page'], book['progress_revision']), ('reading', 30, 1000))
        book = self.put(status='reading', percent=35, page=35, progress_revision=1000)
        self.assertEqual(book['page'], 35)
        self.assertEqual(self.put(status='finished', progress_revision=1000)['status'], 'finished')

    def test_old_finished_snapshot_and_repeated_sync(self):
        self.put(status='finished', percent=100, page=100, bookmark_word=29000)
        old = json.loads(self.reader.export_sync_snapshot().read_text())
        # Even a later timestamp from an old device cannot revive old progress.
        old['library'][0]['updated_at'] = '2099-01-01T00:00:00.000+00:00'
        self.correction()
        (self.reader.SYNC_DIR / 'old-device.json').write_text(json.dumps(old))
        for _ in range(2):
            self.reader.merge_all_sync_snapshots()
            snapshot = json.loads(self.reader.export_sync_snapshot().read_text())['library'][0]
            self.assertEqual((snapshot['status'], snapshot['page'], snapshot['progress_revision']), ('reading', 30, 1000))
            self.assertIsNone(snapshot['bookmark_word'])

    def test_new_correction_from_other_device_then_advance(self):
        self.put(status='finished', percent=100, page=100)
        snap = json.loads(self.reader.export_sync_snapshot().read_text())
        snap['library'][0].update(status='reading', percent=25, page=25, finished_at=None, progress_revision=2000)
        (self.reader.SYNC_DIR / 'new-device.json').write_text(json.dumps(snap))
        self.reader.merge_all_sync_snapshots()
        book = self.put(status='reading', percent=28, page=28, progress_revision=2000)
        self.assertEqual(book['page'], 28)
        self.assertEqual(book['progress_revision'], 2000)

    def test_reset_want_and_metadata_after_correction(self):
        self.correction()
        self.assertEqual(self.put(rating=4)['page'], 30)
        book = self.put(status='want')
        self.assertEqual((book['status'], book['percent'], book['page']), ('want', 0, None))
        self.assertGreater(book['progress_revision'], 1000)

    def test_migration_retains_existing_progress(self):
        self.put(status='reading', percent=42, page=42)
        with sqlite3.connect(self.reader.DB_PATH) as db:
            db.execute('ALTER TABLE library DROP COLUMN progress_revision')
        self.reader.init_db()
        self.reader.init_db()
        book = self.put(rating=3)
        self.assertEqual((book['page'], book['percent'], book['progress_revision']), (42, 42, 0))

    def test_invalid_revision(self):
        for revision in (-1, 'invalid', None, True, 1.5, 9007199254740992):
            response = self.client.put('/api/library/123', json={'title':'Test', 'progress_revision':revision})
            self.assertEqual(response.status_code, 400)


if __name__ == '__main__':
    unittest.main()
